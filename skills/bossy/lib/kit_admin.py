"""kit-admin (port of lib/kit_admin.py minus learn, which is lib/learn.py): the kit's git hooks, the landing queue, health
and setup lines (weekly audit, mirrors, org layer, browser policy), the weekly kit tests, the state-lint supervise flag.
Usage: bossy.py prepush (stdin: git's pre-push lines) | precommit | land take -Agent -Session -Dir | release -Agent [-Session] | status.
Land: one kit/* branch at a time rebases, tests and pushes; the next in line gets a 'LAND HELD' board msg on its turn (no polling).
Exit codes: 0 ok · 1 blocked (prepush, precommit) · 2 usage · 3 land take: queued.
Sections: L19 helpers · L52 health · L70 mirrors · L141 org layer · L301 browser policy · L391 impact gate · L494 prepush ·
  L569 land · L705 weekly tests · L814 state lint · L844 precommit · L899 health verb"""
import datetime, glob, json, os, re, subprocess, sys
import os.path as osp
from typing import Literal

from _kit import cli, config, jsonio, paths, proc
from bossy.lib import util

CREW_RX = r'^(coordinator|kitty|devy|revy|checky|briefy|datay|opsy|rechy|vidy|watchy|steppy)\b'
LAND = 'kit-land'


# ---- helpers: git, python, the main clone
def _root():
    return paths.KIT_DIR


def _git(*a, root=None, timeout=60):
    """git -C <root> ...: (code, stdout lines)."""
    r = proc.git(root or _root(), *a, timeout=timeout)
    return r.code, [x for x in str(r.out or '').splitlines() if x.strip()]


def _git1(*a, root=None):
    c, o = _git(*a, root=root)
    return o[0].strip() if not c and o else ''


def _kitbag(*a, timeout=300):
    return proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(_root(), 'skills', 'bossy', 'kitbag.py'), *a], timeout=timeout)


def main_root():
    """Use-KitMainRoot: the main clone is the kit root of gate paths (a kit worktree reads its main clone's runtime)."""
    return paths.main_clone(_root())


def main_path(name):
    return paths.kit_path(name, kit=main_root())


def _in_worktree():
    return osp.isfile(osp.join(_root(), '.git'))


# ---- health: the weekly audit nudge (kitAudit.everyDays; 0 = off), quiet while a kitty works
def health_lines_audit():
    every = util.fparam('kitAudit.everyDays', 7)
    if every <= 0:
        return None
    am, last = paths.kit_path('last-kitty-audit'), None
    if osp.exists(am):
        last = util.parse_at((jsonio.read_text(am) or '').strip())
    if last and (util.now() - last).days < every:
        return None
    live = util.fparam('kitAudit.liveBeatMinutes', 60)
    busy = [e for e in util.read_json_files(paths.kit_path('board'))
            if (e.get('type') == 'kitty' or str(e.get('agent', '')).startswith('kitty')) and e.get('status') != 'left' and (util.minutes_since(e.get('beat')) or 1e9) < live]
    if not busy:
        return f"Kit audit due (last {last.astimezone().strftime('%Y-%m-%d') if last else 'never'}, every {util._num(every)} days): spawn one kitty agent (bossy E13)."
    return None


# ---- mirrors: kitMirrors = kit remotes that follow origin/main (no network: refs as last fetched or pushed)
def mirror_state(kit=None):
    kit = kit or _root()
    o = _git1('rev-parse', '-q', '--verify', 'refs/remotes/origin/main', root=kit)
    if not o:
        return []
    out = []
    for m in dict.fromkeys(str(x) for x in (config.setting('kitMirrors', []) or []) if re.fullmatch(r'[A-Za-z0-9][\w.-]*', str(x)) and x != 'origin'):
        r, lr = _git1('rev-parse', '-q', '--verify', f'refs/remotes/{m}/main', root=kit), [0, 0]
        if r and r != o:
            lr = [int(x) for x in (_git1('rev-list', '--left-right', '--count', f'{r}...{o}', root=kit) or '0 0').split()]
        out.append(dict(remote=m, state='unknown' if not r else 'ok' if r == o else 'diverged' if lr[0] else 'behind', behind=lr[1], ahead=lr[0]))
    return out


def sync_mirrors(kit=None):
    """A behind / never-seen mirror gets origin/main, fast-forward only; a refusal fetches its main; one try per sync.everyMinutes."""
    kit, lines = kit or _root(), []
    sf = osp.join(paths.kit_path('cache', create=True), 'kit-mirror-fail.txt')
    if osp.exists(sf) and (util.now().timestamp() - osp.getmtime(sf)) / 60 < util.fparam('sync.everyMinutes'):
        return lines
    gp = os.environ.get('GIT_TERMINAL_PROMPT')
    os.environ['GIT_TERMINAL_PROMPT'] = '0'   # stored credentials or a refusal, never a login prompt
    try:
        for ms in [m for m in mirror_state(kit) if m['state'] in ('behind', 'unknown')]:
            r = proc.run_exe('git', ['-C', kit, 'push', ms['remote'], 'refs/remotes/origin/main:refs/heads/main'], timeout=120)
            if r.code:
                proc.run_exe('git', ['-C', kit, 'fetch', '-q', ms['remote'], 'main'], timeout=120)
                with open(sf, 'w', encoding='utf-8') as fh:
                    fh.write(paths.kit_stamp())
                last = [x for x in f'{r.out}\n{r.err}'.splitlines() if x.strip()]
                lines.append(f"FAILED {ms['remote']}: {last[-1] if last else ''}")
            else:
                if osp.exists(sf):
                    os.remove(sf)
                lines.append(f"pushed {ms['remote']}: origin/main{f' (+{ms['behind']} commit(s))' if ms['behind'] else ''}")
    finally:
        if gp is None:
            os.environ.pop('GIT_TERMINAL_PROMPT', None)
        else:
            os.environ['GIT_TERMINAL_PROMPT'] = gp
    return lines


def mirror_drift(ms):
    st = {'behind': f"{ms['behind']} commit(s) behind origin/main", 'diverged': f"diverged from origin/main ({ms['ahead']} of its own, {ms['behind']} behind)"}
    return f"kit mirror {ms['remote']} {st.get(ms['state'], 'never pushed or fetched')}"


def health_lines_mirror():
    return [f"{mirror_drift(ms)}: bossy.py supervise -AutoFix pushes it (fast-forward only)"
            f"{'; diverged: a person merges its commits into origin/main first' if ms['state'] == 'diverged' else ''}" for ms in mirror_state() if ms['state'] != 'ok']


def supervise_flags_mirror(auto_fix=False):
    if _in_worktree():   # a kit worktree: the main clone's sweep does it
        return []
    bad = [m for m in mirror_state() if m['state'] != 'ok']
    if not bad:
        return []
    out = []
    if auto_fix:
        out += [dict(level='INFO', what=f'auto-fixed: kit mirror {x}') for x in sync_mirrors() if x.startswith('pushed ')]
        bad = [m for m in mirror_state() if m['state'] != 'ok']
    for ms in bad:
        act = (f"A person merges {ms['remote']}/main into origin/main (or drops its commits); never a force push" if ms['state'] == 'diverged'
               else f"bossy.py supervise -AutoFix pushes it: git push {ms['remote']} origin/main:main (fast-forward; a refusal: git fetch {ms['remote']}, check its auth)")
        out.append(dict(level='WATCH', what=f'KIT MIRROR: {mirror_drift(ms)}', action=act))
    return out


# ---- org layer: the private org repo at <kit>/org (SETUP.md "Org layer")
def _no_cred(u):
    return re.sub(r'//[^/@\s]+@', '//', u or '')


def _net(args, bucket=''):
    fn = util._core('net', 'net_exe')
    return fn('git', args, bucket) if fn else proc.run_exe('git', args, timeout=120)


def resolve_org_repo():
    """org.repo: its URL; none = no org layer; unset = the first kit remote whose <url>-org answers."""
    s = str(config.setting('org.repo', '') or '')
    if s:
        return '' if s == 'none' else s
    os.environ['GIT_TERMINAL_PROMPT'] = '0'   # an unknown repo must fail, never prompt for a login
    for rn in _git('remote')[1]:
        u = _git1('remote', 'get-url', rn.strip())
        if u:
            cand = re.sub(r'\.git$', '', u) + '-org.git'
            if _net(['ls-remote', '--heads', cand]).code == 0:
                return cand
    return ''


def org_layer():
    """State (no network): none | missing | ok | behind | changed."""
    d, repo = config.org_dir(), str(config.setting('org.repo', '') or '')
    repo = '' if repo == 'none' else repo
    if not osp.exists(osp.join(d, '.git')):
        return dict(dir=d, repo=repo, state='missing' if repo else 'none', behind=0, ahead=0, changes=0)
    st = _git('status', '--porcelain=v1', '--branch', root=d)[1]
    hd = st[0] if st else ''
    b = int(m.group(1)) if (m := re.search(r'behind (\d+)', hd)) else 0
    a = int(m.group(1)) if (m := re.search(r'ahead (\d+)', hd)) else 0
    c = len(st[1:])
    repo = repo or _git1('remote', 'get-url', 'origin', root=d)
    return dict(dir=d, repo=repo, state='changed' if a or c else 'behind' if b else 'ok', behind=b, ahead=a, changes=c)


def _md(d):
    fs = [osp.join(d, f) for f in (os.listdir(d) if osp.isdir(d) else []) if f.endswith('.md') and osp.isfile(osp.join(d, f))]
    return sorted(fs, key=osp.getmtime)


def update_org_rules(if_stale=False):
    """rules/org = org/rules minus the blocks a personal rule replaces (kitbag.py rules --write); if_stale: only when a source is newer."""
    src, dst = osp.join(config.org_dir(), 'rules'), osp.join(_root(), 'rules', 'org')
    if not osp.exists(src) and not osp.exists(dst):
        return []
    if if_stale:
        srcs = sorted(_md(src) + [f for f in _md(osp.join(_root(), 'rules')) if f.endswith('.local.md')], key=osp.getmtime)
        made = _md(dst)
        orphan = [f for f in made if not osp.exists(osp.join(src, osp.basename(f)))]
        if made and (not srcs or osp.getmtime(made[0]) >= osp.getmtime(srcs[-1])) and not orphan:
            return []
    r = _kitbag('rules', '--write')
    return [x for x in f'{r.out}\n{r.err}'.splitlines() if x.strip()]


def org_skill_names():
    d = osp.join(config.org_dir(), 'skills')
    return sorted(n for n in (os.listdir(d) if osp.isdir(d) else []) if osp.isfile(osp.join(d, n, 'SKILL.md')))


def _link_target(p):
    try:
        return os.readlink(p)
    except OSError:
        return ''


def _is_link(p):
    return osp.islink(p) or (hasattr(osp, 'isjunction') and osp.isjunction(p))


def _mklink(lnk, tg):
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', lnk, tg], capture_output=True, check=False)
    else:
        os.symlink(tg, lnk, target_is_directory=True)


def update_org_skills():
    """skills/<name> links to org/skills/<name>; a folder already there wins; a link to a dropped org skill is removed."""
    sk = osp.join(_root(), 'skills')
    org = osp.normpath(osp.abspath(osp.join(config.org_dir(), 'skills'))).rstrip('\\/')
    out = []
    for n in sorted(os.listdir(sk)) if osp.isdir(sk) else []:
        p = osp.join(sk, n)
        tg = re.sub(r'^\\\\\?\\', '', _link_target(p))
        if _is_link(p) and tg and tg.lower().startswith(org.lower()) and not osp.exists(tg):
            os.rmdir(p) if os.name == 'nt' else os.unlink(p)
            out.append(f'skill {n}: link removed (gone from the org layer)')
    for n in org_skill_names():
        lnk, tg = osp.join(sk, n), osp.join(org, n)
        if not osp.lexists(lnk):
            _mklink(lnk, tg)
            out.append(f'skill {n}: linked from the org layer')
        elif not _is_link(lnk):
            out.append(f"skill {n}: skills/{n} is a folder, used instead of the org layer's (delete it to use the shared one)")
        else:
            cur = re.sub(r'^\\\\\?\\', '', _link_target(lnk))
            if re.search(r'[\\/]org[\\/]skills[\\/][^\\/]+[\\/]?$', cur) and osp.normpath(cur).rstrip('\\/').lower() != tg.lower():   # an old org clone's link
                os.rmdir(lnk) if os.name == 'nt' else os.unlink(lnk)
                _mklink(lnk, tg)
                out.append(f'skill {n}: relinked to this org layer')
    return out


def health_lines_org():
    ol, out = org_layer(), []
    if ol['state'] == 'missing':
        out.append(f"org layer missing ({_no_cred(ol['repo'])}): bossy.py setup clones it (SETUP.md \"Org layer\")")
    elif ol['state'] == 'behind':
        out.append(f"org layer {ol['behind']} commit(s) behind: bossy.py setup pulls it")
    elif ol['state'] == 'changed':
        out.append(f"org layer: {ol['changes']} uncommitted file(s), {ol['ahead']} unpushed commit(s) (org lessons, rules): commit + push them in {ol['dir']} (its own GitLab-only repo)")
    if ol['state'] != 'none':
        update_org_rules(if_stale=True)
    return out


def setup_lines_org(undo=False, clean=False):
    """Clone or fast-forward the org layer, then rules/org and the skill links; never in a kit worktree."""
    if _in_worktree():
        return []
    d, out = config.org_dir(), []
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    if not osp.exists(osp.join(d, '.git')):
        repo = resolve_org_repo()
        if not repo:   # no org layer: nothing to say
            return []
        had = osp.isdir(d) and bool(os.listdir(d))
        r = _net(['clone', '--quiet', repo, d], 'git-clone')
        if getattr(r, 'timed_out', False) and not had and osp.exists(d):   # a half clone would pass the .git check next time
            import shutil
            shutil.rmtree(d, ignore_errors=True)
        if r.code != 0:
            return [f'org layer: clone of {repo} failed (exit {r.code}; git host login? check its auth status, never log in headlessly): {str(r.err or "").strip()}']
        if not str(config.setting('org.repo', '') or ''):   # remember it: health then knows a missing clone
            cf = config.config_file()
            lc = jsonio.read_json(cf) if osp.exists(cf) else {}
            lc = lc if isinstance(lc, dict) else {}
            config.set_cfg_at(lc, 'org.repo', _no_cred(repo))
            jsonio.write_atomic(cf, json.dumps(lc, indent=2, ensure_ascii=False))
        out.append(f'org layer: cloned {_no_cred(repo)} into {d}')
    else:
        ol = org_layer()
        if ol['changes']:
            out.append(f"org layer: {ol['changes']} uncommitted file(s) in {d}: not pulled (commit + push them first)")
        else:
            r = _net(['-C', d, 'pull', '--ff-only', '--quiet'])
            if r.code != 0:
                out.append(f'org layer: pull failed (exit {r.code}): {str(r.err or "").strip()}')
    out += [f'org layer: {x}' for x in update_org_rules() if x]
    out += [f'org layer: {x}' for x in update_org_skills()]
    return out


# ---- browser policy: browsers.chromePolicies -> HKCU\Software\Policies\<key> (setup -BrowserPolicy [-Undo] [-Clean])
def set_browser_policy(undo=False, root=r'Software\Policies'):
    pol = config.setting('browsers.chromePolicies', None)
    if not isinstance(pol, dict) or not pol:
        return None
    if os.name != 'nt':
        return 'browser policies: HKCU only (Windows); elsewhere use the OS policy store (Linux /etc/opt/chrome/policies/managed, macOS managed preferences)'
    import winreg as reg   # arch-ok: the os.name check above returns first off Windows
    verb = 'setup -BrowserPolicy' + (' -Undo' if undo else '')
    done = []
    try:
        for b, vals in pol.items():
            key, names = root + '\\' + b.replace('/', '\\'), []
            for n, v in (vals or {}).items():
                try:
                    with reg.OpenKey(reg.HKEY_CURRENT_USER, key) as k:
                        cur = reg.QueryValueEx(k, n)[0]
                except OSError:
                    cur = None
                if undo:   # only the kit's own value (an admin's other value stays)
                    if cur is not None and str(cur) == str(v):
                        with reg.OpenKey(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as k:
                            reg.DeleteValue(k, n)
                        names.append(n)
                    continue
                if str(cur) == str(v):
                    continue
                with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as k:
                    reg.SetValueEx(k, n, 0, reg.REG_SZ if isinstance(v, str) else reg.REG_DWORD, v)
                names.append(f'{n}={v}')
            while undo and len(key) > len(root):   # undo leaves no empty key behind (root stays)
                try:
                    with reg.OpenKey(reg.HKEY_CURRENT_USER, key) as k:
                        sub, nv, _ = reg.QueryInfoKey(k)
                    if sub or nv:
                        break
                    reg.DeleteKey(reg.HKEY_CURRENT_USER, key)
                except FileNotFoundError:
                    pass
                key = key.rsplit('\\', 1)[0]
            if names:
                done.append(f"{b}: {', '.join(names)}")
    except OSError as e:
        if not re.search(r'(?i)denied|unauthori|not allowed', str(e)):
            return f'browser policies: not written ({e})'
        bp = osp.join(_root(), 'skills', 'bossy', 'bossy.py')
        return f"browser policies: not written ({e}): run once elevated (one UAC prompt, same user): Start-Process python -Verb RunAs -WindowStyle Hidden -ArgumentList '-X utf8 `\"{bp}`\" {verb}'"   # arch-ok: the Windows-only hint text
    if not done:
        return None
    if undo:
        return f"browser policies removed: {'; '.join(done)}"
    return f"browser policies set (HKCU, every profile of each browser; check <browser>://policy; undo: bossy.py {verb} -Undo): {'; '.join(done)}"


def browser_model_dirs():
    """Model folders left in kit chrome-profiles and Cypress browser profiles."""
    import glob
    cy = osp.join(os.environ.get('APPDATA', ''), 'Cypress', 'cy') if os.name == 'nt' else osp.expanduser('~/.config/Cypress/cy')
    cp = paths.kit_path('chrome-profiles')
    roots = [osp.join(cp, n) for n in (os.listdir(cp) if osp.isdir(cp) else []) if osp.isdir(osp.join(cp, n))]
    roots += [p for p in glob.glob(osp.join(glob.escape(cy), '*', 'browsers', '*', '*')) if osp.isdir(p)] if osp.isdir(cy) else []
    want = ('optimization_guide_model_store', 'OptGuideOnDeviceModel')
    out = []
    for r in roots:
        for top, dirs, _ in os.walk(r):
            depth = top[len(r):].count(os.sep)
            out += [osp.join(top, d) for d in dirs if d in want]
            if depth >= 1:
                dirs[:] = []
    return out


def browser_model_line(clean=False):
    dirs = browser_model_dirs()
    if not dirs:
        return None
    mb = round(sum(osp.getsize(osp.join(t, f)) for d in dirs for t, _, fs in os.walk(d) for f in fs) / 2 ** 20)
    if not clean:
        return f'browser models: {len(dirs)} folder(s), {mb} MB left in test profiles; delete: bossy.py setup -BrowserPolicy -Clean'
    import shutil
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)
    left = [d for d in dirs if osp.exists(d)]
    return f"browser models: deleted {len(dirs) - len(left)} folder(s) ({mb} MB){f'; {len(left)} in use (close that browser, rerun): ' + ', '.join(left) if left else ''}"


def setup_lines_browser(undo=False, clean=False):
    return [x for x in (set_browser_policy(undo), browser_model_line(clean)) if x]


# ---- impact gate: a kit/* branch commits only files its impact receipts cover (same blob); a push to main also needs their areas green
def impact_gate(stage, blobs, tree='', sha=''):
    """Test-KitImpactGate: hit lines (empty = pass). blobs: {path: blob sha ('' = deleted)}. Escape: KIT_IMPACT_OK=<decision id>, logged."""
    root = _root()
    br = _git1('rev-parse', '--abbrev-ref', 'HEAD')
    if sha and _git('merge-base', '--is-ancestor', sha, 'refs/remotes/origin/main')[0] == 0:   # already on origin/main: a mirror push
        return []
    if sha and not br.startswith('kit/'):   # a push of a kit branch from elsewhere
        br = (_git('for-each-ref', '--points-at', sha, '--format=%(refname:short)', 'refs/heads/kit/*')[1] or [''])[0].strip()
    if not br.startswith('kit/') or not blobs:
        return []
    hits = []
    if stage == 'push':   # the landing queue: another branch first in line blocks (KIT_IMPACT_OK skips tests, not the line)
        g = land_gate(br)
        if g:
            hits.append(g)
    ok = os.environ.get('KIT_IMPACT_OK', '')
    if ok:
        dk = jsonio.read_json(osp.join(main_path('decisions'), f'{ok}.json')) if re.fullmatch(r'[\w.-]+', ok) else None
        if not isinstance(dk, dict) or dk.get('status') != 'answered' or re.match(CREW_RX, str(dk.get('by') or '')):
            return hits + [f'IMPACT      KIT_IMPACT_OK={ok} names no answered owner decision (bossy.py decide ask, the owner answers)']
        lf = osp.join(main_path('audit'), datetime.date.today().isoformat(), 'guard.jsonl')
        util.append_jsonl(lf, dict(at=paths.kit_stamp(), event='kit-impact-ok', decision=ok, stage=stage, branch=br, files=list(blobs)))
        print(f'pre-{stage}: impact gate skipped: KIT_IMPACT_OK={ok} (logged)')
        return hits
    rf = osp.join(main_path('work'), 'impact', re.sub(r'[^\w.-]', '-', br) + '.json')
    rcpt = (jsonio.read_json(rf) or {}).get('receipts') or []
    need, f_area, miss = [], {}, []
    for f in blobs:
        cov = [r for r in rcpt if (r.get('files') or {}).get(f) is not None and str(r['files'][f]) == str(blobs[f])]
        if not cov:
            miss.append(f)
            continue
        c = cov[-1]   # the newest receipt of the blob: the pick kit-tests ran
        f_area[f] = [x for x in ((c.get('fileAreas') or {}).get(f) or c.get('areas') or []) if x]
        need += [x for x in f_area[f] if x not in need]
    code_rx = r'\.(ps1|psm1|py|js|mjs|cjs|sh)$|^\.githooks/'
    bare = [f for f in f_area if blobs[f] and not f_area[f] and re.search(code_rx, f)]
    if bare:
        hits.append(f"IMPACT      no test area picked for {len(bare)} code file(s) ({', '.join(bare[:6])}): add a case naming the file or its changed function to the area that should cover it, then flow --impact-diff")
    ex = (jsonio.read_json(osp.join(_root(), 'skills', 'crafty', 'kit.example.json')) or {})
    tp = config.setting('tests.policy.kit', ((ex.get('tests') or {}).get('policy') or {}).get('kit')) or {}
    tp_on = re.fullmatch(r'(?i)true|on', str(tp.get('on', ''))) is not None
    g_code = [f for f in blobs if blobs[f] and re.search(r'\.(ps1|psm1|py|mjs|js|sh)$', f) and not f.startswith('tests/')]
    gr = None
    if g_code:
        full = [r for r in rcpt if r.get('gap') and r.get('files') and all(str((r['files'] or {}).get(f)) == str(blobs[f]) for f in g_code)]
        gr = full[-1] if full else None
    if tp_on and g_code and not gr and not miss:
        hits.append('COVER-GAP   no impact-diff receipt holds every pushed code file as it is now: python -X utf8 skills/bossy/kitbag.py flow --impact-diff')
    if tp_on and gr and float(gr['gap'].get('pct', 0)) < float(tp.get('gapTargetPct', 0)):
        g = gr['gap']
        hits.append(f"COVER-GAP   {g.get('gap')} of {g.get('lines')} changed code line(s) no check runs or names: {util._num(g.get('pct'))} % covered, under tests.policy.kit.gapTargetPct"
                    f" {tp.get('gapTargetPct')} ({', '.join((g.get('units') or [])[:6])}): add a case to the area that owns each, then flow --impact-diff")
    if miss:
        hits.append(f"IMPACT      no impact receipt (after the last edit, sections --fix and tools --write) for {len(miss)} {stage} file(s) as they are now ({', '.join(miss[:6])}): python -X utf8 skills/bossy/kitbag.py flow --impact-diff")
    if stage == 'push' and need:
        red = _red_areas(root, need, f_area, tree)
        if red:
            hits.append(f"IMPACT      no green kit-tests run of this tree for area(s) {', '.join(red)}: python -X utf8 tests/kit_tests.py --area {','.join(red)}; hold the landing lease first"
                        ' (bossy.py land take: HELD -> rebase, test, push, land release), so no other push makes you rerun')
    return hits


def _red_areas(root, need, f_area, tree):
    """Areas without a green kit-tests record of this tree, or of another tree whose differing files none of them touch."""
    recs = []
    lf = osp.join(main_path('logs'), 'kit-tests-areas.jsonl')
    for line in (jsonio.read_text(lf) or '').splitlines() if osp.exists(lf) else []:
        try:
            recs.append(json.loads(line))
        except ValueError:
            pass
    diffs, a_txt, a_rel = {}, {}, {}

    def rel(a):
        """The area's pytest file (tests/py/<marker>/test_<area, - as _>.py), relative to root."""
        if a not in a_rel:
            hit = glob.glob(osp.join(root, 'tests', 'py', '*', f"test_{a.replace('-', '_')}.py"))
            a_rel[a] = osp.relpath(hit[0], root).replace('\\', '/') if hit else ''
        return a_rel[a]

    def named(a, f):
        if a not in a_txt:
            a_txt[a] = (jsonio.read_text(osp.join(root, rel(a))) or '') if rel(a) else ''
        return re.search(r'(?<![\w.-])' + re.escape(f.split('/')[-1]) + r'(?![\w-])', a_txt[a]) is not None

    def on_tree(r, a):
        t = str(r.get('tree') or '')
        if t == tree:
            return True
        if t not in diffs:
            c, o = _git('diff', '--name-only', '--no-renames', t, tree, root=root)
            diffs[t] = ['?'] if c else o
        return not [f for f in diffs[t] if f == '?' or f in (rel(a), 'tests/py/conftest.py', 'tests/kit_tests.py') or a in f_area.get(f, []) or named(a, f)]
    red = []
    for a in need:
        ok = [r for r in recs if isinstance(r.get('areas'), dict) and a in r['areas'] and on_tree(r, a)]
        if not ok or ok[-1]['areas'][a] != 'pass':
            red.append(a)
    return red


# ---- prepush: local files, org paths, org terms, impact gate (the kit's .githooks/pre-push)
def prepush(*_git_args):   # git passes <remote> <url>; the refs come on stdin
    root, zero, hits = _root(), '0' * 40, []
    raw = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    ups = [dict(lsha=p[1], rref=p[2], rsha=p[3]) for p in (ln.split() for ln in raw.splitlines() if ln.strip()) if len(p) >= 4 and p[1] != zero]
    revs = []
    for u in ups:
        rl = _git('rev-list', u['lsha'], '--not', '--remotes')[1] if u['rsha'] == zero else _git('rev-list', f"{u['rsha']}..{u['lsha']}")[1]
        revs += [r for r in rl if r not in revs]
    if revs:
        files = []
        for r in revs:
            files += [f for f in _git('diff-tree', '--no-commit-id', '--name-only', '--diff-filter=ACMR', '-r', r)[1] if f not in files]
        if files:
            ign = []
            for i in range(0, len(files), 100):
                ign += _git('check-ignore', '--no-index', '--', *files[i:i + 100])[1]
            xb, xn = [], ''   # old `# kitbag <kind> <name>` exclude blocks list files the kit now tracks
            exf = _git1('rev-parse', '--path-format=absolute', '--git-path', 'info/exclude')
            for ln in (jsonio.read_text(exf) or '').splitlines() if exf and osp.exists(exf) else []:
                m = re.match(r'^# kitbag \S+ (.+)$', ln)
                if m:
                    xn = '' if m.group(1).strip() == 'end' else m.group(1).strip()
                elif not ln.strip():
                    xn = ''
                elif xn:
                    xb.append(ln.strip().lstrip('/'))
            hits += [f'LOCAL FILE  {f} is git-ignored or local-only (.gitignore / .git/info/exclude) but a pushed commit carries it: git rm --cached it and amend' for f in ign if f not in xb]
            hits += [f'ORG PATH    {f} is org-layer content: it belongs in the org repo (git -C <kit>/org), never in the kit'
                     for f in files if re.match(r'^(org|rules/org)/', f) or re.search(r'(^|/)kit\.(org|personal\.local)\.json$', f)]
    for u in [u for u in ups if u['rref'] == 'refs/heads/main'][-1:]:
        pbase = u['rsha'] if u['rsha'] != zero else _git1('merge-base', u['lsha'], 'origin/main')
        pf = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', pbase, u['lsha'])[1] if pbase else []
        pb = {f: '' for f in pf}
        for ln in _git('-c', 'core.quotepath=off', 'ls-tree', '-r', u['lsha'], '--', *pf)[1] if pf else []:
            m = re.match(r'^\S+ blob (\w+)\t(.+)$', ln)
            if m:
                pb[m.group(2)] = m.group(1)
        hits += impact_gate('push', pb, _git1('rev-parse', f"{u['lsha']}^{{tree}}"), u['lsha'])
    terms = [t for t in os.environ.get('KIT_ORG_TERMS', '').split(',') if t.strip()] or list(util.need('bossy.lib.learn:org_terms')())
    if not terms:
        print('pre-push: no orgTerms (org layer kit.org.json or kit.local.json) - org-term scan skipped')
    else:
        out = osp.join(paths.kit_path('tmp', create=True), f'kit-prepush-{os.getpid()}.json')
        r = _kitbag('lint', root, '--warn', '--no-flow', '--org-terms', ','.join(terms), '--json', out)
        if not osp.exists(out):
            hits.append(f'LINT        kitbag.py lint failed (exit {r.code}, no JSON): the org-term scan of the working tree did not run')
        probs = jsonio.read_json(out) if osp.exists(out) else []
        probs = probs if isinstance(probs, list) else [probs] if probs else []
        if osp.exists(out):
            os.remove(out)
        hits += [f"ORG TERM    {p.get('where')}: {p.get('problem')}" for p in probs if p.get('code') == 'ORG-TERM']
        other = [p for p in probs if p.get('code') != 'ORG-TERM']
        if other:
            print(f'pre-push: warning: kit-lint reports {len(other)} other problem(s) (python skills/bossy/kitbag.py lint)')
        rx = []
        for t in (t.strip() for t in terms):
            stem = t.rstrip('*')
            rx.append((t, re.compile(r'(?<![\w-])' + re.escape(stem) + ('' if t.endswith('*') else r'(?![\w-])'), 0 if stem != stem.lower() else re.I)))
        for r0 in revs:
            for line in _git('show', '--format=', '--unified=0', '--no-color', r0)[1]:
                if not line.startswith('+') or line.startswith('+++'):
                    continue
                hit = next((t for t, x in rx if x.search(line)), None)
                if hit:
                    hits.append(f'ORG TERM    commit {r0[:8]} adds "{hit}": {line[:120]}')
    if hits:
        print(f'pre-push: BLOCKED - {len(hits)} problem(s):')
        for h in dict.fromkeys(hits):
            print(f'  {h}')
        print('Fix them (the kit is public and generic: org values belong in *.local.* files or localOnly paths), then push again.')
        return 1
    return 0


# ---- land: one kit/* branch at a time rebases, tests and pushes main; FIFO lock entry with a board session (_kit.gate locks)
def dir_tests_running(d, h=None):
    """Test-KitDirTestsRunning: a live kit-tests run of the worktree d (its kit-tests-src-<pid> snapshot, a python process) keeps
    the land turn and restarts the grace clock (gate.lock_holder_ok calls it during a land sweep)."""
    if not d or not osp.isdir(d):
        return False
    tr = osp.join(d, paths.MAP['runtimeDir'], paths.MAP['runtime']['tmp'].rstrip('/'))
    on = False
    import psutil
    for n in os.listdir(tr) if osp.isdir(tr) else []:
        m = re.match(r'^kit-tests-src-.*-(\d+)$', n) or re.match(r'^kit-tests-src-(\d+)$', n)
        sd = osp.join(tr, n)
        if not m or not osp.isdir(sd):
            continue
        try:
            p = psutil.Process(int(m.group(1)))
            if re.match(r'(?i)^python', p.name()) and p.create_time() <= osp.getmtime(sd) + 1:   # a reused pid started later
                on = True
                break
        except (psutil.Error, ValueError):
            pass
    if on and h is not None:
        h['seen'] = paths.kit_stamp()
        if h.get('graceLeft') is not None:
            h['graceLeft'] = h['graceMin'] = None
    return on


def land_line(st):
    """Get-KitLandLine: the holder, then the waiters by time."""
    held = (st.get('held') or {}).get(LAND)
    wait = sorted([w for w in st.get('waiting') or [] if w.get('lock') == LAND], key=lambda w: util.parse_at(w.get('at')) or util.now())
    return [x for x in [held] + wait if x]


def _with_main(fn):
    """Use-KitMainRoot: gate paths of the main clone while fn runs."""
    k0 = paths.KIT_DIR
    paths.KIT_DIR = main_root()
    try:
        return fn()
    finally:
        paths.KIT_DIR = k0


def update_land(action, agent='', session='', branch='', dir_=''):
    """take | release | sweep under the lock; the head of the line holds it; the new holder gets a 'LAND HELD' board msg."""
    from _kit import gate, leases

    def mine(x):
        return x.get('session') == session if session else x.get('agent') == agent

    def body():
        with jsonio.locked(gate.lock_file()):
            gate.LAND_SWEEP = True   # only here: a land entry past its grace is dropped
            try:
                st = gate.lock_state()
            finally:
                gate.LAND_SWEEP = False
            gone = [x for x in gate._LOCK['dropped'] if x.get('lock') == LAND]
            gate._LOCK['dropped'] = [x for x in gate._LOCK['dropped'] if x.get('lock') != LAND]
            if action == 'take' and not [x for x in land_line(st) if mine(x)]:
                me = leases.new_lease(agent, session)
                me.update(seen=paths.kit_stamp(), lock=LAND, holder=agent, branch=branch, dir=dir_)
                st['waiting'].append(me)
            out = [x for x in land_line(st) if mine(x)] if action == 'release' else []
            if action == 'release':
                if st['held'].get(LAND) and mine(st['held'][LAND]):
                    st['held'].pop(LAND)
                st['waiting'] = [w for w in st['waiting'] if not (w.get('lock') == LAND and mine(w))]
            nxt, line = None, land_line(st)
            if line and not st['held'].get(LAND):
                hd = line[0]
                st['waiting'] = [w for w in st['waiting'] if not (w.get('lock') == LAND and w.get('session') == hd.get('session'))]
                hd['at'] = paths.kit_stamp()
                st['held'][LAND] = nxt = hd
            gate.save_lock_state(st)
            return dict(line=land_line(st), next=nxt, out=out, gone=gone)
    r = _with_main(body)
    for o in r['out'] + r['gone']:
        leases.write_lease_log('release', 'land', LAND, dict(agent=o.get('holder'), session=o.get('session'), branch=o.get('branch'), at=o.get('at'), seen=o.get('seen')),
                               'reclaim: quiet past idle.graceMinutes' if o in r['gone'] else '')
    n = r['next']
    if n:
        leases.write_lease_log('acquire', 'land', LAND, dict(agent=n.get('holder'), session=n.get('session'), branch=n.get('branch'), at=n.get('at')))
        if not mine(n):   # wake the next in line: it waits for this message, never polls land status
            try:
                util.need('crafty.lib.supervise_report:send_board_msg')(agent or 'supervise', n.get('holder'),
                                                                        f"LAND HELD: your turn ({n.get('branch')}): rebase on origin/main, kit-tests once, push, then bossy.py land release -Agent {n.get('holder')}", 'note', 'kit-land')
            except Exception as e:
                print(f"land: {n.get('holder')} not messaged ({e}): it sees HELD on its next land take", file=sys.stderr)
    return r['line']


def land_gate(branch):
    """Test-KitLandGate: a pre-push hit while another branch is first in line."""
    from _kit import gate
    line = _with_main(lambda: land_line(gate.lock_state()))
    hd = line[0] if line else None
    if hd and str(hd.get('branch') or '') != branch:
        return (f"LAND        {hd.get('holder')} ({hd.get('branch')}) is first in the kit landing queue since {util.hhmm(hd.get('at'))}: bossy.py land take -Agent <id> -Session <board session>"
                ' -Dir <worktree> queues you; keep working (review, docs), rebase and test only once it says HELD')
    return None


def land(action: Literal['take', 'release', 'status'], *, agent='', session='', dir_=''):
    if action == 'take' and not (agent and session and dir_):
        cli.stop('usage: bossy.py land take -Agent <RUN-ID> -Session <board session> -Dir <kit worktree> | release -Agent <RUN-ID> [-Session <s>] | status')
    if action == 'release' and not agent:
        cli.stop('usage: bossy.py land release -Agent <RUN-ID> [-Session <board session>]')
    br = _git1('rev-parse', '--abbrev-ref', 'HEAD', root=dir_) if dir_ else ''
    if action == 'take' and not br.startswith('kit/'):
        cli.stop(f"land take: -Dir is on '{br}', not a kit/* branch")
    if action == 'status':
        from _kit import gate
        line = _with_main(lambda: land_line(gate.lock_state()))
    else:
        line = update_land(action, agent, session, br, dir_)

    def fmt(x, i):
        return f"{f'#{i + 1} waiting' if i else 'HELD'} {x.get('holder')} {x.get('branch')} since {util.hhmm(x.get('at'))}"
    if action == 'take':
        pos = next((i for i, x in enumerate(line) if x.get('session') == session), 0)
        if not pos:
            print(f'LAND HELD {br}: rebase on origin/main, kit-tests once, push, then: bossy.py land release -Agent {agent} -Session {session}')
            return 0
        print(f"LAND QUEUED #{pos + 1} behind {fmt(line[0], 0)}: keep working (review, docs, revy); no rebase or kit-tests until a board msg 'LAND HELD'"
              ' tells you (it arrives with your next tool call or board beat; never poll land status)')
        return 3
    if action == 'release':
        print(f"LAND released by {agent}; {f'next: {fmt(line[0], 0)} (board msg sent)' if line else 'the line is empty'}")
        return 0
    util.emit([fmt(x, i) for i, x in enumerate(line)] or 'LAND free: nobody in line')
    return 0


# ---- weekly tests: the full kit suite while nothing runs (supervise -AutoFix), else the essential set once per changed tree
def _green_lines():
    f = osp.join(paths.kit_path('cache'), 'kit-tests-green.txt')
    return (jsonio.read_text(f) or '').splitlines() if osp.exists(f) else []


def green_tree_date(tree):
    """Get-KitGreenTreeDate: the tree's stamp date ('-' = no date), '' = not stamped."""
    gl = [x for x in _green_lines() if x.split(' ')[0] == tree]
    if not gl:
        return ''
    parts = gl[-1].split(' ', 1)
    return parts[1] if len(parts) > 1 and parts[1] else '-'


def last_green(s):
    """The weekly run's greenAt or the newest dated kit-tests-green.txt stamp of any tree; None = none."""
    ds = [x.split(' ', 1)[1] for x in _green_lines() if ' ' in x] + [str((s or {}).get('greenAt') or '')]
    ts = [t for t in (util.parse_at(d) for d in ds if d) if t]
    return max(ts) if ts else None


def full_tests_state():
    sf = osp.join(paths.kit_path('cache', create=True), 'kit-tests-full.json')
    return dict(file=sf, log=osp.join(paths.kit_path('logs', create=True), 'kit-tests-full.txt'), s=jsonio.read_json(sf) if osp.exists(sf) else None)


def weekly_tests(idle):
    """Invoke-KitWeeklyTests: read a finished run once (lines for supervise), start the next when idle and due."""
    kt = osp.join(_root(), 'tests', 'kit_tests.py')
    if os.environ.get('KIT_TESTS_SNAPSHOT') or not osp.exists(kt):   # inside a test run: never
        return []
    fs, out = full_tests_state(), []
    sf, lf, s = fs['file'], fs['log'], fs['s']
    if isinstance(s, dict) and not s.get('read') and not proc.pid_alive(s.get('pid'), s.get('start')):   # finished since the last beat: read once
        s['read'] = True
        log = (jsonio.read_text(lf) or '').splitlines() if osp.exists(lf) else []
        tails = [x for x in log if re.match(r'^(\d+) failure\(s\) in', x)]
        tail, ess = (tails[-1] if tails else ''), s.get('set') == 'essential'
        kind = 'essential' if ess else 'full'
        queued = not tail and any(x.startswith('kit-tests: QUEUED-SKIP') for x in log)
        boot = None
        try:
            from _kit import leases
            boot = leases.boot_time()
        except NotImplementedError:
            pass
        st0 = util.parse_at(s.get('start'))
        if not tail and st0 and (queued or (boot and util.parse_at(boot) > st0)):   # cut by a restart or a full queue: due again at the next idle beat
            s['essAt' if ess else 'at'] = paths.kit_stamp('stored', st0 - datetime.timedelta(days=1))
            s['cut'] = 'queued' if queued else 'machine restart'
            if queued:
                out.append(f'kit tests ({kind}): skipped, queued behind another kit-tests run; due again at the next idle beat')
        elif tail.startswith('0 failure'):
            if not ess:
                s['greenAt'] = s.get('start')
            s['essTree'] = str(s.get('tree') or '')
        else:
            out.append(f"kit tests ({kind}): {tail or 'no total (crashed)'}, {len([x for x in log if x.startswith('  [')])} failed check(s): {lf}")
        jsonio.write_atomic(sf, json.dumps(s, separators=(',', ':')))
    s = s if isinstance(s, dict) else {}
    if not idle or (s and proc.pid_alive(s.get('pid'), s.get('start'))):
        return out
    tree = _git1('rev-parse', 'HEAD^{tree}')   # an unchanged kit (its tree green-stamped) never reruns
    if tree and green_tree_date(tree):
        return out
    retry, days = util.fparam('kitTests.retryHours', 24), util.fparam('kitTests.fullEveryDays', 7)

    def within(k, hours):
        t = util.parse_at(s.get(k))
        return bool(t) and (util.now() - t).total_seconds() / 3600 < hours
    if days > 0 and not within('greenAt', days * 24) and not within('at', retry):
        kind = 'full'
    elif tree and tree != str(s.get('essTree') or '') and not (tree == str(s.get('tree') or '') and within('essAt', retry)):
        kind = 'essential'   # owner 2026-12-01: once per kit change, never by each agent
    else:
        return out
    cmd = [sys.executable, '-X', 'utf8', kt, *(['--full'] if kind == 'full' else ['--set', 'essential']), '--detached']
    env = dict(os.environ, KIT_PRIORITY='background', KIT_TESTS_WIDE='1')
    st = dict(at=paths.kit_stamp() if kind == 'full' else str(s.get('at') or ''), read=False, greenAt=str(s.get('greenAt') or ''), set=kind, tree=tree,
              essTree=str(s.get('essTree') or ''), essAt=paths.kit_stamp())   # a full run's try counts for essential too
    try:
        fl = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.DETACHED_PROCESS) if os.name == 'nt' else 0
        os.makedirs(osp.dirname(lf), exist_ok=True)
        with open(lf, 'w', encoding='utf-8') as log_fh:   # the child keeps its own handle
            p = subprocess.Popen(cmd, env=env, creationflags=fl, stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT,
                                 start_new_session=os.name != 'nt')
        if os.name != 'nt':
            os.setpriority(os.PRIO_PROCESS, p.pid, 10)
        st.update(pid=p.pid, start=proc.pid_start(p.pid))
    except OSError as e:   # stamped: no retry every beat
        st['read'] = True
        out.append(f'kit tests (full): the run did not start ({e}); next try in 24 h')
    jsonio.write_atomic(sf, json.dumps(st, separators=(',', ':')))
    return out


def health_lines_full_tests():
    days = util.fparam('kitTests.fullEveryDays', 7)
    if days <= 0:
        return None
    s = full_tests_state()['s'] or {}
    g, st0 = last_green(s), util.parse_at(s.get('start'))
    run = ''
    if st0 and (not g or st0 > g):
        run = f", last run {st0.astimezone().strftime('%Y-%m-%d')}" + (' (running)' if proc.pid_alive(s.get('pid'), s.get('start')) else ' (not green: log kit-tests-full.txt)' if s.get('read') else '')
    return f"Kit tests (full, every {util._num(days)} days while idle): last green {g.astimezone().strftime('%Y-%m-%d') if g else 'never'}{run}."


# ---- state lint: unreadable state files (STATE.md) in supervise; the python child starts with the sweep, read in its section
_STATE_LINT = {}


def supervise_prefetch_state_lint():
    from _kit import leases, net
    try:
        since = str(3 * int(leases.beat_minutes()))
    except NotImplementedError:
        since = '30'
    try:
        _STATE_LINT['run'] = net.start_exe(proc.python_exe(), ['-X', 'utf8', osp.join(_root(), 'skills', 'bossy', 'kitbag.py'), 'state', 'lint', '--json', '--since', since])
    except Exception:
        _STATE_LINT['run'] = None


def supervise_flags_state_lint(auto_fix=False):
    from _kit import net
    r = _STATE_LINT.pop('run', None)
    if not r:
        return []
    sl = net.receive_exe(r, 8.0)
    try:
        rows = json.loads(sl.out or '[]')
    except ValueError:
        rows = []
    return [dict(level='WATCH', what=f"state file {b.get('file')}: {b.get('problem')}", action='Readers skip it: fix or move it aside, then kitbag.py state lint')
            for b in rows if isinstance(b, dict) and b.get('level') == 'BAD']


# ---- precommit: section maps, agents' Character / tools lines, node --check, impact gate, lint (.githooks/pre-commit)
def _unstaged(root, path):
    """Test-UnstagedEdits: never stage the user's changes."""
    r = proc.run_exe('git', ['-C', root, 'status', '--porcelain', '--', path])
    return any(len(x) > 1 and x[1] != ' ' for x in str(r.out or '').splitlines())


def precommit():
    root = _root()
    if not proc.python_exe():
        print('pre-commit: BLOCKED - python is not installed (kitbag lint / flow cannot run)')
        return 1
    sec = [f for f in _git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '--', '*.py', '*.js')[1] if not _unstaged(root, f)]
    if sec:
        _kitbag('sections', '--fix', *[osp.join(root, f) for f in sec])
        for f in sec:
            if _unstaged(root, f):
                _git('add', '--', f)
                print(f'pre-commit: Sections: map of {f} regenerated and staged')
    for f in _git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '--', '*.py')[1]:   # a broken hook script fails open
        r = proc.run_exe(sys.executable, ['-m', 'py_compile', osp.join(root, f)])
        if r.code:
            print(f"pre-commit: BLOCKED - py_compile {f}: {' '.join(f'{r.out}{r.err}'.splitlines()[:4])}")
            return 1
    if _git('diff', '--cached', '--name-only', '--', 'agents/*', 'skills/crafty/kit.example.json')[1]:
        dirty = _git('diff', '--name-only', '--', 'agents/*')[1]   # a person's unstaged agent edit is never staged for them
        _kitbag('tools', '--write')
        for f in [f for f in _git('diff', '--name-only', '--', 'agents/*')[1] if f not in dirty]:
            _git('add', '--', f)
            print(f'pre-commit: {f} regenerated from the manifest and staged')
    stb = {}
    for ln in _git('-c', 'core.quotepath=off', 'diff', '--cached', '--raw', '--no-renames', '--no-abbrev')[1]:
        m = re.match(r'^:\S+ \S+ \S+ (\w+) \w+\t(.+)$', ln)
        if m:
            stb[m.group(2)] = '' if re.fullmatch(r'0+', m.group(1)) else m.group(1)
    ig = impact_gate('commit', stb)
    if ig:
        print('pre-commit: BLOCKED - impact gate:')
        util.emit([f'  {x}' for x in ig])
        return 1
    out = osp.join(paths.kit_path('tmp', create=True), f'kit-precommit-{os.getpid()}.json')
    r = _kitbag('lint', root, '--no-flow', '--reuse', '--json', out)
    if r.code > 1 or not osp.exists(out):
        print(f'pre-commit: BLOCKED - kitbag lint did not run (exit {r.code}, no JSON)')
        return 1
    probs = jsonio.read_json(out)
    probs = probs if isinstance(probs, list) else [probs] if probs else []
    os.remove(out)
    if probs:
        print(f'pre-commit: BLOCKED - kit-lint: {len(probs)} problem(s):')
        util.emit([f"  {p.get('code')} {p.get('where')}: {p.get('problem')}" for p in probs[:25]])
        return 1
    return 0


# ---- health verb: the SessionStart hook (bossy.py Invoke-Health); no network but the 10-min fetch (-Fetch)
def set_bash_python(env_file=None):
    """Set-KitBashPython: the real python first on Git Bash's PATH (Claude Code sources CLAUDE_ENV_FILE before each Bash command)."""
    env_file = env_file or os.environ.get('CLAUDE_ENV_FILE')
    exe = proc.python_exe()
    if os.name != 'nt' or not env_file or not exe or not osp.isabs(exe):
        return
    d = osp.dirname(exe).replace('\\', '/')
    line = f'export PATH="/{d[0].lower()}{d[2:]}:$PATH"'   # C:/x -> /c/x (Git Bash)
    if line not in (jsonio.read_text(env_file) or '').splitlines():
        with open(env_file, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


def _health_kit_lines(kit):
    if not osp.exists(osp.join(kit, '.git')):
        return [f'kit: {kit} is not a git clone of the kit repo (install: README Quick start)']
    ex = util.kit_cmd('orch', ['setup', '-Exclude'], timeout=120).out.splitlines()
    st = _git('status', '--porcelain=v1', '--branch', root=kit)[1]
    head = st[0] if st else ''
    parts = [f'{x} (pre-push refused them)' for x in ex if x.startswith('dropped ')]
    if len(st) > 1:
        parts.append(f'{len(st) - 1} uncommitted change(s) (commit + push them, or list org-only paths in kit.local.json localOnly)')
    m = re.search(r'\.\.\.(\S+)', head)
    if m:
        b, a = re.search(r'behind (\d+)', head), re.search(r'ahead (\d+)', head)
        parts += [f'{b.group(1)} commit(s) behind {m.group(1)} (git -C {kit} pull --rebase once no agents run)'] if b else []
        parts += [f'{a.group(1)} commit(s) ahead of {m.group(1)} (push them)'] if a else []
    if _git1('config', 'core.hooksPath', root=kit) != '.githooks':
        parts.append(f"pre-push gate off (run: python -X utf8 {osp.join(paths.SKILLS, 'bossy', 'bossy.py')} setup)")
    pf = paths.kit_path('kit-protect')
    rows = [x for x in (jsonio.read_text(pf) or '').splitlines() if x] if osp.exists(pf) else []
    bad = ['unchecked'] if not rows else [x for x in rows if not re.match(r'^\S+ (ok|set|skip)', x)]
    if bad:
        parts.append(f"origin main protection: {', '.join(bad)} (run: bossy.py setup)")
    return [f"kit: {'; '.join(parts)}"] if parts else []


def health(*, flow=False, fetch=False, checks=False):
    """Invoke-Health: SessionStart lines (bossy Events) as the hook JSON; -Checks: lint + tools (background); -Flow / -Fetch: the fetch."""
    from bossy.lib import hooks
    kit = paths.KIT_DIR
    py = proc.python_exe()
    with_py = bool(py and (osp.isabs(py) or proc.which(py)))
    set_bash_python()
    if checks:   # 6-7 s: background, health shows the last run
        if with_py:
            print(' '.join(_kitbag('lint', kit, '--summary', '--warn', '--no-flow').out.splitlines()))
            util.emit(_kitbag('tools', '--deploy').out.splitlines())
        return 0
    if flow or fetch:
        if fetch and osp.exists(osp.join(kit, '.git')):
            fh = osp.join(kit, '.git', 'FETCH_HEAD')   # one fetch per 10 min across sessions
            if not osp.exists(fh) or (util.now().timestamp() - osp.getmtime(fh)) / 60 >= 10:
                _git('fetch', '--quiet', root=kit, timeout=120)
                od = config.org_dir(kit)
                if od and osp.exists(osp.join(od, '.git')):   # the org layer's behind count (health)
                    proc.run_exe('git', ['-C', od, 'fetch', '--quiet'], timeout=120, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
            try:
                from _kit import params
                params.wake_due()   # reboot or wake: re-evaluate learned params
            except Exception as e:
                print(f'health: wake check: {e}', file=sys.stderr)
        return 0
    msgs = _health_kit_lines(kit)
    hook = None
    if sys.stdin is not None and not sys.stdin.isatty():   # workflows die with their session
        try:
            hook = json.loads(sys.stdin.read() or 'null')
        except ValueError:
            hook = None
    hooks.run('register_session', hook=hook)
    stopped = []
    if not isinstance(hook, dict) or hook.get('source') != 'compact':
        from bossy.lib import board
        crashed = board.set_crashed()   # crash or power loss: a gone process -> crashed
        closed = hooks.run('close_finished_runs')   # finished, never closed: off the list
        if closed:
            msgs.append(f'closed {len(closed)} finished run record(s) nobody closed')
        try:
            stopped_runs, list_lines = util.need('bossy.lib.launch:stopped_runs'), util.need('bossy.lib.launch:list_lines')
        except NotImplementedError as e:   # launch not ported yet: no run lines
            print(f'health: {e}', file=sys.stderr)
            stopped_runs, list_lines = (lambda **k: []), (lambda **k: [])
        for s in [s for s in stopped_runs(hours=24) if not s.get('paused')]:
            for x in [f for f in (s.get('file'), s.get('selfFile')) if f]:
                try:
                    util.update_entry(x, lambda j: None if j.get('crashed') else {**j, 'crashed': paths.kit_stamp()})
                except Exception:
                    pass
        listed = list_lines(hours=24, brief=True)   # resume -All's window
        owned = [x for x in listed if x.startswith('owned by ')]
        stopped = [x for x in listed if not x.startswith('owned by ')]
        if owned:
            msgs.append(f"runs of other live sessions: {len(owned)} ({'; '.join(owned)}): no resume or recover here")
        if stopped:
            orch = osp.join(paths.SKILLS, 'bossy', 'bossy.py')
            cr = f'; {len(crashed)} board agent(s) marked crashed' if crashed else ''
            msgs.append(f"paused/crashed runs: {len(stopped)} ({'; '.join(stopped)}){cr}. Do: & '{orch}' resume -All (bossy E3); "
                        'finished ones: bossy.py launch -Done -RunId <id>.')
    if with_py:
        try:
            msgs += list(util.need('crafty.lib.supervise_report:background_call')('health checks', osp.join(paths.SKILLS, 'bossy', 'bossy.py'), ['health', '-Checks']) or [])
        except Exception as e:
            print(f'health: background checks: {e}', file=sys.stderr)
    from bossy.lib import sessions
    od = list(sessions.beat_overdue() or [])
    msgs += od   # after a compaction too
    if not od and (stopped or [r for r in util.read_json_files(paths.kit_path('board')) if r.get('status') not in ('left', 'crashed')]):
        al = sessions.beat_arm_line()
        msgs.append(al if str(al).startswith('heartbeat held') else f'heartbeat: {al}')
    msgs += hooks.run('os_beat_health') + hooks.run('sessions_line')
    try:   # runOn spawn rule
        roc = util.need('crafty.lib.local_model:run_on_counts')()
    except Exception:
        roc = None
    if roc and (roc.get('local') or roc.get('mode') == 'local'):
        msgs.append(f"local model: {roc.get('local')} unit(s) local, {roc.get('fallbacks')} fallback(s) 24 h: per spawn & "
                    f"'{osp.join(paths.SKILLS, 'crafty', 'crafty.py')}' local resolve -Unit <type>@<kind>; local -> its launch line (refused: cloud, say so)")
    try:
        from _kit import host
        rs = host.repo_sweep()
    except Exception:
        rs = None
    if rs:
        def one(r):
            return (f"{r.get('repo')} {r.get('branches')} branches · {r.get('worktrees')} worktrees"
                    + (f" · {r.get('removable')} to clean" if r.get('removable') else '') + (f" · {r.get('kept')} kept" if r.get('kept') else ''))
        at = util.parse_at(rs.get('at'))
        msgs.append(f"repos ({at.astimezone().strftime('%m-%d %H:%M') if at else ''} sweep): {'; '.join(one(r) for r in rs.get('repos') or [])} "
                    '(kept = unpushed, open or dirty: bossy.py cleanup -DryRun -Detail)')
    try:
        due = util.need('bossy.lib.outcomes:retro_due')()
    except Exception:
        due = None
    if due:
        msgs.append(f'Kit learning: {due}. Run /tidy to turn them into lessons and rule updates.')
    msgs += hooks.run('health_lines')   # weekly audit nudge, mirrors, org, orphans, ...
    rf = osp.join(kit, 'ROUTER.md')
    router = (jsonio.read_text(rf) or '').strip() if osp.exists(rf) else ''
    text = (' | '.join(str(m) for m in msgs) + ' (bossy Events)') if msgs else ''
    if len(text) > 3000:
        text = text[:3000] + ' ... (bossy.py health for all)'
    from _kit import status
    util.emit(status.session_start_text(text, hook, router))
    return 0
