"""kit-admin (port of lib/kit_admin.py minus learn, which is lib/learn.py): the kit's git hooks, the landing queue, health
and setup lines (weekly audit, mirrors, org layer, browser policy), the weekly kit tests, the state-lint supervise flag.
Usage: bossy.py prepush (stdin: git's pre-push lines) | precommit | land board|take -Agent -Session -Dir [-After b,..] [-Alone] | release -Agent [-Session] | status | conduct | unboard [-Agent] | wait -Branch [-MaxMinutes 55].
Land: `board` puts a ready branch on the train (a detached `land conduct` lands boarded branches together: one build, one test pass, bisect,
one ff push; LANDED / BOUNCED board msgs); `take` = one branch alone (rebase, test, push); the next in line gets a 'LAND HELD' board msg;
`wait` = one background wait for a branch's train result.
Exit codes: 0 ok / land wait LANDED · 1 blocked (prepush, precommit) / refused (land board) / land wait BOUNCED · 2 usage · 3 not run: land
take queued, land board on a stopped train, land wait on a branch never boarded · 4 land wait: still boarded at -MaxMinutes.
Sections: L23-56 helpers · L59-75 health · L78-149 mirrors · L152-320 org layer · L323-412 browser policy · L415-626 impact gate ·
  L629-713 prepush · L716-890 land · L893-1645 land train · L1648-1766 weekly tests · L1769-1796 state lint ·
  L1799-1857 precommit · L1860-2059 health verb"""
import ast, datetime, glob, json, os, re, subprocess, sys, threading, time
import os.path as osp
from typing import Literal

from _kit import cli, clock, config, jsonio, locks, net, notes, os_, paths, proc
from _kit.gate import dir_tests_running
from bossy.lib import practice_capture, util

LAND = 'kit-land'


# ---- helpers: git, python, the main clone, the crew
crew_rx = config.crew_rx   # decide, scope, practice_capture, devtools_render read it here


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
    return proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(_root(), 'kitlib', 'bossy', 'kitbag.py'), *a], timeout=timeout)


def main_root():
    """Return the main clone root path for gate paths (worktrees read runtime from their main clone)."""
    return paths.main_clone(_root())


def main_path(name):
    return paths.kit_path(name, kit=main_root())


def _in_worktree():
    return osp.isfile(osp.join(_root(), '.git'))


# ---- health: the weekly audit nudge (kitAudit.everyDays; 0 = off), quiet while a kitty works
def health_lines_audit():
    """Return overdue kitty audit reminder line for SessionStart health when past kitAudit.everyDays."""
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
    """Compare main kit checkout and branches against origin mirror state."""
    kit = kit or _root()
    o = _git1('rev-parse', '-q', '--verify', 'refs/remotes/origin/main', root=kit)
    if not o:
        return []
    out, ms = [], config.value('kitMirrors')
    ms = _git('remote', root=kit)[1] if ms is None else ms if isinstance(ms, list) else []   # unset: every remote (KA9: an unlisted mirror fell 250 commits behind); []: none
    for m in dict.fromkeys(str(x).strip() for x in ms if re.fullmatch(r'[A-Za-z0-9][\w.-]*', str(x).strip()) and str(x).strip() != 'origin'):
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
            r = proc.run_exe('git', ['-C', kit, 'push', ms['remote'], 'refs/remotes/origin/main:refs/heads/main'], timeout=120)   # param-ok: hang bound
            if r.code:
                proc.run_exe('git', ['-C', kit, 'fetch', '-q', ms['remote'], 'main'], timeout=120)   # param-ok: hang bound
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
    return [f"{mirror_drift(ms)}: the server's sweep pushes it (fast-forward only)"
            f"{'; diverged: a person merges its commits into origin/main first' if ms['state'] == 'diverged' else ''}" for ms in mirror_state() if ms['state'] != 'ok']


def supervise_flags_mirror(auto_fix=False):
    """Emit supervise flags when main kit checkout is behind or ahead of origin mirror."""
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
               else f"the server's sweep pushes it: git push {ms['remote']} origin/main:main (fast-forward; a refusal: git fetch {ms['remote']}, check its auth)")
        out.append(dict(level='WATCH', what=f'KIT MIRROR: {mirror_drift(ms)}', action=act))
    return out


# ---- org layer: the private org repo at <kit>/org (SETUP.md "Org layer")
def _no_cred(u):
    return re.sub(r'//[^/@\s]+@', '//', u or '')


def _net(args, bucket=''):
    return net.net_exe('git', args, bucket)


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


def supervise_flags_settings(auto_fix=False):
    """Settings drift (kitbag_settings.py drift): a personal value repeating the team's (class a: reset on auto_fix) or breaking a team rule."""
    if _in_worktree():   # the main clone's supervise owns the layers
        return []
    bd = osp.join(paths.KITLIB, 'bossy')
    if bd not in sys.path:
        sys.path.append(bd)
    import kitbag
    return kitbag.plugin('settings').drift(auto_fix)


def health_lines_org():
    """Return SessionStart health line reminding about org-layer drift or setup when needed."""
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
    """Apply (or remove with undo=True) configured Chrome/Edge enterprise policy registry values."""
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
        bp = osp.join(_root(), 'kitlib', 'bossy', 'bossy.py')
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
    """Report (and optionally clean with clean=True) Chrome/Edge browser AI model cache size."""
    dirs = browser_model_dirs()
    if not dirs:
        return None
    mb = round(sum(os_.tree_size(d) for d in dirs) / 2 ** 20)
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
def impact_ok_answered(ok):
    """KIT_IMPACT_OK=<decision id> counts only when that decision is answered by a person (not a crew agent)."""
    dk = jsonio.read_json(osp.join(main_path('decisions'), f'{ok}.json')) if re.fullmatch(r'[\w.-]+', ok or '') else None
    return isinstance(dk, dict) and dk.get('status') == 'answered' and not re.match(crew_rx(), str(dk.get('by') or ''))


def impact_gate(stage, blobs, tree='', sha=''):
    """Evaluate pre-commit/pre-push impact and coverage gates on kit/* branches; returns list of block reasons."""
    root = _root()
    br = _git1('rev-parse', '--abbrev-ref', 'HEAD')
    if sha and _git('merge-base', '--is-ancestor', sha, 'refs/remotes/origin/main')[0] == 0:   # already on origin/main: a mirror push
        return []
    if sha and not br.startswith('kit/'):   # a push of a kit branch from elsewhere
        br = (_git('for-each-ref', '--points-at', sha, '--format=%(refname:short)', 'refs/heads/kit/*')[1] or [''])[0].strip()
    if not br.startswith('kit/') or not blobs:
        return []
    mb = _git1('merge-base', sha or 'HEAD', 'refs/remotes/origin/main')
    if mb:   # a file back at its base blob has no net diff: impact-diff never lists it (tidy-24: IMPACT then COVER-GAP)
        at = _blobs(mb, blobs)
        blobs = {f: b for f, b in blobs.items() if at.get(f, '') != b}
        if not blobs:
            return []
    hits = []
    if stage == 'push':   # the landing queue: another branch first in line blocks (KIT_IMPACT_OK skips tests, not the line)
        g = land_gate(br)
        if g:
            hits.append(g)
    ok = os.environ.get('KIT_IMPACT_OK', '')
    if ok:
        if not impact_ok_answered(ok):
            return hits + [f'IMPACT      KIT_IMPACT_OK={ok} names no answered owner decision (bossy.py decide ask, the owner answers)']
        lf = osp.join(main_path('audit'), clock.now().date().isoformat(), 'guard.jsonl')
        util.append_jsonl(lf, dict(at=paths.kit_stamp(), event='kit-impact-ok', decision=ok, stage=stage, branch=br, files=list(blobs)))
        print(f'pre-{stage}: impact gate skipped: KIT_IMPACT_OK={ok} (logged)')
        return hits
    rcpt, need, f_area, miss = receipt_cover(br, blobs)
    code_rx = r'\.(ps1|psm1|py|js|mjs|cjs|sh)$|^\.githooks/'
    bare = [f for f in f_area if blobs[f] and not f_area[f] and re.search(code_rx, f)]
    if bare:
        hits.append(f"IMPACT      no test area picked for {len(bare)} code file(s) ({', '.join(bare[:6])}): add a case naming the file or its changed function to the area that should cover it, then flow --impact-diff")
    ex = config.example(_root())
    tp = config.setting('tests.policy.kit', ((ex.get('tests') or {}).get('policy') or {}).get('kit')) or {}
    tp_on = re.fullmatch(r'(?i)true|on', str(tp.get('on', ''))) is not None
    g_code = [f for f in blobs if blobs[f] and re.search(r'\.(ps1|psm1|py|mjs|js|sh)$', f) and not f.startswith('kitlib/tests/')]
    gr = None
    if g_code:
        full = [r for r in rcpt if r.get('gap') and r.get('files') and all(str((r['files'] or {}).get(f)) == str(blobs[f]) for f in g_code)]
        gr = full[-1] if full else None
    if tp_on and g_code and not gr and not miss:
        hits.append('COVER-GAP   no impact-diff receipt holds every pushed code file as it is now: python -X utf8 kitlib/bossy/kitbag.py flow --impact-diff')
    if tp_on and gr and float(gr['gap'].get('pct', 0)) < float(tp.get('gapTargetPct', 0)):
        g = gr['gap']
        hits.append(f"COVER-GAP   {g.get('gap')} of {g.get('lines')} changed code line(s) no check runs or names: {util._num(g.get('pct'))} % covered, under tests.policy.kit.gapTargetPct"
                    f" {tp.get('gapTargetPct')} ({', '.join((g.get('units') or [])[:6])}): add a case to the area that owns each, then flow --impact-diff")
    if miss:
        hits.append(f"IMPACT      no impact receipt (after the last edit, sections --fix and tools --write) for {len(miss)} {stage} file(s) as they are now ({', '.join(miss[:6])}): python -X utf8 kitlib/bossy/kitbag.py flow --impact-diff")
    if stage == 'push' and need:
        red = _red_areas(root, need, f_area, tree)
        if red:
            hits.append(f"IMPACT      no green kit-tests run of this tree for area(s) {', '.join(red)}: python -X utf8 kitlib/tests/kit_tests.py --area {','.join(red)}; or bossy.py land board"
                        ' (the train tests and pushes it with the others)')
    return hits


def branch_receipts(br):
    """The branch's impact receipts (flow --impact[-diff] writes <work>/impact/<branch>.json), oldest first."""
    return (jsonio.read_json(osp.join(main_path('work'), 'impact', re.sub(r'[^\w.-]', '-', br) + '.json')) or {}).get('receipts') or []


def reusable_areas(root, areas, tree, br):
    """kit_tests.py reuse: the areas green on this tree or a tree no change of theirs touches (_red_areas strict: any kit file the
    branch's newest pick never mapped, e.g. one a rebase brought, blocks reuse)."""
    rc = (branch_receipts(br) or [{}])[-1]
    f_area = {f: [x for x in (v or rc.get('areas') or []) if x] for f, v in (rc.get('fileAreas') or {}).items()}   # receipt_cover's map: a no-area file touches every area, as the push gate sees it
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=root)
    for f, v in (receipt_cover(br, push_blobs(mb, 'HEAD', root=root))[2] if mb else {}).items():   # the gate's per-blob map: an older receipt can widen a file
        if v:   # an empty map leaves the file to the strict pick
            f_area[f] = sorted(set(f_area.get(f, [])) | set(v))
    cache = {}

    def pick(f):
        """The areas the blast-radius pick (kitbag_flow pick_areas) maps for one unmapped file; None when the pick fails (blocks reuse)."""
        if 'm' not in cache:
            try:
                bd = osp.join(paths.KITLIB, 'bossy')
                if bd not in sys.path:
                    sys.path.append(bd)
                import kitbag
                fl, k = kitbag.plugin('flow'), kitbag.load(root)
                cache['m'] = (fl, k, fl.page_data(k, []), {x: k.texts.get(x, '') for x in k.files}, fl.merge_base(root))
            except Exception:
                cache['m'] = None
        if not cache['m']:
            return None
        fl, k, data, texts, mb = cache['m']
        try:
            return fl.pick_areas(root, data, texts, f, mb)[0] or None   # []: no hunk since the merge-base (a rebase-brought hub): unknown, blocks
        except Exception:
            return None
    red = _red_areas(root, areas, f_area, tree, strict=True, pick=pick)
    return [a for a in areas if a not in red]


def receipt_cover(br, blobs):
    """(receipts, need areas, {file: areas}, files no receipt holds as blobs has them) from the branch's impact receipts."""
    rcpt = branch_receipts(br)
    need, f_area, miss = [], {}, []
    for f in blobs:
        cov = [r for r in rcpt if (r.get('files') or {}).get(f) is not None and str(r['files'][f]) == str(blobs[f])]
        if not cov:
            miss.append(f)
            continue
        c = cov[-1]   # the newest receipt of the blob: the pick kit-tests ran
        f_area[f] = [x for x in ((c.get('fileAreas') or {}).get(f) or c.get('areas') or []) if x]
        need += [x for x in f_area[f] if x not in need]
    return rcpt, need, f_area, miss


def area_recs():
    """The kit-tests area receipt rows (kit_tests.py write_receipt), oldest first; a torn row is skipped."""
    return list(jsonio.read_jsonl(osp.join(main_path('logs'), 'kit-tests-areas.jsonl')))


def head_passes(sha, branch, recs=None):
    """{area: at} the author ran green at commit sha: each area's newest real run on a clean checkout of it (receipt 'sha') passed."""
    last = {}
    for r in (area_recs() if recs is None else recs) if sha else []:
        if r.get('sha') == sha and r.get('clean') and r.get('branch') == branch and isinstance(r.get('areas'), dict):
            last.update({a: (v, r.get('at')) for a, v in r['areas'].items() if a not in (r.get('reused') or [])})
    return {a: at for a, (v, at) in last.items() if v == 'pass'}


def _py_code(r):
    """The ast dump of a git cat-file result, its Sections: map numbers blinded (comments never reach the ast; docstrings stay:
    scripts print __doc__); None: no blob or no parse."""
    try:
        return ast.dump(ast.parse(_map_blind(r.out))) if not r.code else None
    except (SyntaxError, ValueError):
        return None


def _red_areas(root, need, f_area, tree, recs=None, diff=None, strict=False, pick=None):
    """Areas without a green kit-tests record of this tree, or of another tree whose differing files none of them touch.
    recs / diff(tree_a, tree_b) -> (code, files): the area records and the tree diff (tests pass their own).
    strict: a kit file the receipt never mapped touches every area, or only those pick(file) -> [area] | None (None: unknown) names.
    A code change to kitlib/tests/<file> (setup every run loads: conftest, helpers, mysqld, contracts, pytest.ini) or to the area's
    test file in any marker folder (deleted too) touches it."""
    recs = area_recs() if recs is None else recs
    diff = diff or (lambda t1, t2: _git('diff', '--name-only', '--no-renames', t1, t2, root=root))
    diffs, a_txt, a_rel = {}, {}, {}

    def rel(a):
        """The area's pytest files on disk (kitlib/tests/<marker>/test_<area, - as _>.py, every marker: kit_tests.py area_files), relative to root."""
        if a not in a_rel:
            a_rel[a] = tuple(osp.relpath(h, root).replace('\\', '/') for h in sorted(glob.glob(osp.join(root, 'kitlib', 'tests', '*', f"test_{a.replace('-', '_')}.py"))))
        return a_rel[a]

    named_seen, tree_seen = {}, {}

    def named(a, f):
        if (a, f) not in named_seen:
            named_seen[a, f] = named_in(a, f)
        return named_seen[a, f]

    def named_in(a, f):
        if a not in a_txt:
            a_txt[a] = '\n'.join(jsonio.read_text(osp.join(root, x)) or '' for x in rel(a))
        if re.search(r'(?<![\w.-])' + re.escape(f.split('/')[-1]) + r'(?![\w-])', a_txt[a]):
            return True
        if f.endswith('.py') and re.search(rf'(?m)^\s*(?:from|import)\s+{re.escape(f.split("/")[-1][:-3])}\b(?!\.)', a_txt[a]):   # from helpers import x: the pythonpath top-level import
            return True
        pkg, _, mod = (f[7:-3].replace('/', '.') if f.startswith('kitlib/') and f.endswith('.py') else '').rpartition('.')   # kitfn('crafty.lib.gate'), from crafty.lib import gate
        return bool(mod) and re.search(rf'(?<![\w.]){re.escape(pkg)}\.{mod}\b|from {re.escape(pkg)} import [^\n]*\b{mod}\b', a_txt[a]) is not None

    picked = {}

    def unmapped_hit(a, f):
        if pick is None:
            return True
        if f not in picked:
            picked[f] = pick(f)
        return picked[f] is None or a in picked[f]

    code_seen = {}

    def code_changed(t, f):
        """False: f differs between the trees in comments or docstrings only (LAND-COMMENT: the green run still holds)."""
        if (t, f) not in code_seen:
            same = f.endswith('.py') and all(re.fullmatch(r'[0-9a-f]{40}', x) for x in (t, tree)) and \
                (p := _py_code(proc.git(root, 'cat-file', '-p', f'{t}:{f}'))) is not None and p == _py_code(proc.git(root, 'cat-file', '-p', f'{tree}:{f}'))
            code_seen[t, f] = not same
        return code_seen[t, f]

    def on_tree(r, a):
        t = str(r.get('tree') or '')
        if t == tree:
            return True
        if (t, a) not in tree_seen:
            if t not in diffs:
                c, o = diff(t, tree)
                diffs[t] = ['?'] if c else o
            tree_seen[t, a] = not any(f == '?' or (re.fullmatch(rf"kitlib/tests/([^/]+|[^/]+/test_{a.replace('-', '_')}\.py)", f) or a in f_area.get(f, []) or named(a, f)
                                      or (strict and f.startswith('kitlib/') and f not in f_area and unmapped_hit(a, f))) and code_changed(t, f) for f in diffs[t])   # strict: a kit file the pick never mapped
        return tree_seen[t, a]
    red = []
    for a in need:   # the newest real run on a matching tree decides (newest first: 500 records x every diff file hung land board)
        last = next((r for r in reversed(recs) if isinstance(r.get('areas'), dict) and a not in (r.get('reused') or []) and (a in r['areas'] and on_tree(r, a)
                     or not strict and a in (r.get('fromAreas') or {}) and str(r.get('tree')) == tree)), None)   # a train reuse: the push gate, its exact tree only
        if not last or {**(last.get('fromAreas') or {}), **last['areas']}.get(a) != 'pass':
            red.append(a)
    return red


# ---- prepush: local files, org paths, org terms, impact gate (the kit's .githooks/pre-push)
def push_blobs(base, head, root=None):
    """{path: blob sha ('' = deleted)} of the files head changes over base: the impact gate's input (prepush, the land train)."""
    pf = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', base, head, root=root)[1] if base else []
    return {f: '' for f in pf} | _blobs(head, pf, root)


def _blobs(rev, files, root=None):
    """{path: blob sha} of files at rev (git ls-tree); none listed: {}."""
    rows = _git('-c', 'core.quotepath=off', 'ls-tree', '-r', rev, '--', *files, root=root)[1] if files else []
    return {m.group(2): m.group(1) for ln in rows if (m := re.match(r'^\S+ blob (\w+)\t(.+)$', ln))}


def push_revs(ups, remote, root=None):
    """The commits a push publishes: each pushed sha over <remote>/main (else origin/main) and its old remote sha, never `--not --remotes`
    (2026-12-09: stale remote-tracking refs of a rewritten history hid org-term commits from the scan)."""
    main = next((m for m in (f'refs/remotes/{remote}/main', 'refs/remotes/origin/main') if _git1('rev-parse', '-q', '--verify', m, root=root)), '')
    out = []
    for u in ups:
        rs = u.get('rsha') or ''
        old = [rs] if rs.strip('0') and _git1('cat-file', '-t', rs, root=root) == 'commit' else []   # git's rsha is the live remote value
        out += _git('rev-list', u['lsha'], '--not', *([main] if main else ['--remotes']), *old, root=root)[1]
    return list(dict.fromkeys(out))


def prepush(*_git_args):   # git passes <remote> <url>; the refs come on stdin
    """Git pre-push hook verifying branch protection, lint, and impact-gate test receipts."""
    root, zero, hits = _root(), '0' * 40, []
    raw = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    refs = [p for p in (ln.split() for ln in raw.splitlines() if ln.strip()) if len(p) >= 4]
    ups = [dict(lsha=p[1], rref=p[2], rsha=p[3]) for p in refs if p[1] != zero]
    if any(p[1] == zero and p[2] == 'refs/heads/main' for p in refs):
        print('pre-push: BLOCKED - main is never deleted')
        return 1
    if refs and not ups:   # deletes only (wt remove's wip/<branch> after LANDED): no content to scan; an untracked file in the clone refused it (tidy-27)
        return 0
    revs = push_revs(ups, _git_args[0] if _git_args else 'origin')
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
                     for f in files if re.match(r'^(org|rules/org|rules/notes)/', f) or re.search(r'(^|/)kit\.(org|personal\.local)\.json$', f)]
    for u in [u for u in ups if u['rref'] == 'refs/heads/main'][-1:]:
        pbase = u['rsha'] if u['rsha'] != zero else _git1('merge-base', u['lsha'], 'origin/main')
        hits += impact_gate('push', push_blobs(pbase, u['lsha']), _git1('rev-parse', f"{u['lsha']}^{{tree}}"), u['lsha'])
    terms = [t for t in os.environ.get('KIT_ORG_TERMS', '').split(',') if t.strip()] or list(notes.org_terms())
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
            print(f'pre-push: warning: kit-lint reports {len(other)} other problem(s) (python kitlib/bossy/kitbag.py lint)')
        hits += notes.commit_org_terms(revs, terms)
    if hits:
        print(f'pre-push: BLOCKED - {len(hits)} problem(s):')
        for h in dict.fromkeys(hits):
            print(f'  {h}')
        print('Fix them (the kit is public and generic: org values belong in *.local.* files or localOnly paths), then push again.')
        return 1
    return 0


# ---- land: one kit/* branch at a time rebases, tests and pushes main; FIFO lock entry with a board session (_kit.gate locks)
def land_line(st):
    """Return active land lock queue: held holder followed by waiters sorted by timestamp."""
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


def update_land(action, agent='', session='', branch='', dir_='', pid=0, at=''):
    """take | release | sweep under the lock; the head of the line holds it; the new holder gets a 'LAND HELD' board msg.
    pid: a process holder (the train conductor: alive = its pid); at: its place in line (the train: its first boarding)."""
    from _kit import gate, leases

    def mine(x):
        return x.get('session') == session if session else x.get('agent') == agent

    def body():
        with locks.locked(gate.lock_file()):
            gate.LAND_SWEEP = True   # only here: a land entry past its grace is dropped
            try:
                st = gate.lock_state()
            finally:
                gate.LAND_SWEEP = False
            gone = [x for x in gate._LOCK['dropped'] if x.get('lock') == LAND]
            gate._LOCK['dropped'] = [x for x in gate._LOCK['dropped'] if x.get('lock') != LAND]
            hd0, back = st['held'].get(LAND), None
            t0, cap = util.parse_at((hd0 or {}).get('at')), util.fparam('kitTests.landHoldMinutes', 20)
            if t0 and cap > 0 and len(land_line(st)) > 1 and (util.now() - t0).total_seconds() / 60 > cap and not hd0.get('pid') \
                    and not dir_tests_running(str(hd0.get('dir') or '')):   # over the cap with others waiting, no test run of its own: to the line's end
                back = st['held'].pop(LAND)
                back.update(at=paths.kit_stamp(), requeued=int(back.get('requeued') or 0) + 1)
                st['waiting'].append(back)
            if action == 'take' and not [x for x in land_line(st) if mine(x)]:
                me = leases.new_lease(agent, session, pid=pid)
                me.update(seen=paths.kit_stamp(), lock=LAND, holder=agent, branch=branch, dir=dir_)
                if at:
                    me['at'] = at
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
            return dict(line=land_line(st), next=nxt, out=out, gone=gone, back=back)
    r = _with_main(body)
    from crafty.lib import supervise_report
    if r['back'] and not mine(r['back']):
        try:
            supervise_report.send_board_msg(agent or 'supervise', r['back'].get('holder'),
                                                                    f"LAND REQUEUED ({r['back'].get('branch')}): held over kitTests.landHoldMinutes with others waiting; you are last in line: no push, wait for LAND HELD", 'note', 'kit-land')
        except Exception as e:
            print(f"land: {r['back'].get('holder')} not messaged ({e})", file=sys.stderr)
    for o in r['out'] + r['gone']:
        leases.write_lease_log('release', 'land', LAND, dict(agent=o.get('holder'), session=o.get('session'), branch=o.get('branch'), at=o.get('at'), seen=o.get('seen')),
                               'reclaim: quiet past idle.graceMinutes' if o in r['gone'] else '')
    n = r['next']
    if n:
        leases.write_lease_log('acquire', 'land', LAND, dict(agent=n.get('holder'), session=n.get('session'), branch=n.get('branch'), at=n.get('at')))
        if not mine(n) and n.get('holder') != TRAIN_AGENT:   # wake the next in line: it waits for this message (the conductor polls)
            try:
                supervise_report.send_board_msg(agent or 'supervise', n.get('holder'),
                                                                        f"LAND HELD: your turn ({n.get('branch')}): rebase on origin/main, kit-tests once, push, then bossy.py land release -Agent {n.get('holder')}", 'note', 'kit-land')
            except Exception as e:
                print(f"land: {n.get('holder')} not messaged ({e}): it sees HELD on its next land take", file=sys.stderr)
    return r['line']


def land_gate(branch):
    """Pre-push gate blocking branch push while another branch holds the front of the land line."""
    from _kit import gate
    line = _with_main(lambda: land_line(gate.lock_state()))
    hd = line[0] if line else None
    if hd and str(hd.get('branch') or '') != branch:
        return (f"LAND        {hd.get('holder')} ({hd.get('branch')}) is first in the kit landing queue since {util.hhmm(hd.get('at'))}: bossy.py land board -Agent <id> -Session <board session>"
                ' -Dir <worktree> puts you on the train (it tests and pushes)')
    return None


def board_session_refusal(agent, session):
    """'' when -Session is the agent's board SESSION (or the board names none for it); else the refusal naming the valid one
    (tidy-23: a CLI session id s21720 was taken, board beat failed, the hold was reclaimed)."""
    from _kit import status
    rows = [x for x in status.read_json_files(paths.kit_path('board')) if str(x.get('agent') or '') == agent and x.get('status') != 'left']
    if not rows or any(str(x.get('session') or '') == session for x in rows):
        return ''
    return f"land: -Session {session} is not {agent}'s board session: pass -Session {rows[-1].get('session')} (board join printed SESSION)"


def land_wait(branch, max_minutes):
    """land wait: one background wait for a boarded branch's train result -> 0 LANDED, 1 BOUNCED, 3 not boarded and no result, 4 still boarded at the cap."""
    from _kit.os_ import wait_change
    br = branch if branch.startswith('kit/') else f'kit/{branch}'
    since = min((str(e.get('at') or '') for e in train_state().get('boarded') or [] if e.get('branch') == br), default=None)
    if since is None:   # not boarded now: nothing to wait for (an older result is not this board's)
        print(f'LAND NOT BOARDED {br}: bossy.py land board -Agent <id> -Session <s> -Dir <wt> first; land status lists past results')
        return 3

    def done():   # train_record drops the boarded entry and writes its result in one locked write
        s = train_state()
        if any(e.get('branch') == br for e in s.get('boarded') or []):
            return None
        return next((x for t in reversed(s.get('trains') or []) for x in reversed(t.get('branches') or [])
                     if x.get('branch') == br and str(x.get('at') or '') >= since), None) or {'result': ''}
    got = wait_change(done, [osp.dirname(train_file())], max_minutes * 60, 10)
    if not got:
        print(f"LAND WAITING {br}: still boarded after {max_minutes:g} min; bossy.py land status names the train's phase, then rerun land wait")
        return 4
    if not got.get('result'):
        print(f'LAND NOT BOARDED {br}: no train result; bossy.py land board -Agent <id> -Session <s> -Dir <wt> first')
        return 3
    print(f"{got['result']} {br} {got.get('sha') or got.get('why') or ''}".rstrip())
    return 0 if got['result'] == 'LANDED' else 1


def land(action: Literal['board', 'take', 'release', 'status', 'conduct', 'unboard', 'wait'], *, agent='', session='', dir_='', after: list = None,
         alone: bool = False, text='', branch='', max_minutes: float = 55):
    """Coordinate `bossy.py land` lock and train queue actions."""
    if action == 'wait':
        return land_wait(branch, max_minutes) if branch else cli.stop('usage: bossy.py land wait -Branch <kit/branch> [-MaxMinutes 55] [-Agent <RUN-ID>]')
    if action in ('take', 'board') and not (agent and session and dir_):
        cli.stop('usage: bossy.py land board|take -Agent <RUN-ID> -Session <board session> -Dir <kit worktree> [-After <branch,..>] [-Alone]'
                 " | release -Agent <RUN-ID> [-Session <s>] | status | conduct | unboard [-Agent <RUN-ID> -Text '<why>'] | wait -Branch <b> [-MaxMinutes 55]")
    if action in ('take', 'board') and (why := board_session_refusal(agent, session)):
        cli.stop(why)
    if action == 'unboard':
        return land_unboard(agent, text)
    if action == 'conduct' and not os.environ.get(CONDUCTOR_ENV):   # by hand: detached, never in the caller's shell
        return conduct_detached()
    if action == 'release' and not agent:
        cli.stop('usage: bossy.py land release -Agent <RUN-ID> [-Session <board session>]')
    br = _git1('rev-parse', '--abbrev-ref', 'HEAD', root=dir_) if dir_ else ''
    if action in ('take', 'board') and not br.startswith('kit/'):
        cli.stop(f"land {action}: -Dir is on '{br}', not a kit/* branch")
    if action == 'board':
        return land_board(agent, session, dir_, br, after or [], alone)
    if action == 'conduct':
        return conduct()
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
    util.emit(([fmt(x, i) for i, x in enumerate(line)] or ['LAND free: nobody in line']) + train_lines())
    return 0


# ---- land train: boarded branches land together: one build, one test pass of the red areas, bisect on failure, one ff push
TRAIN_AGENT, TRAIN_BRANCH = 'land-train', 'kit/train'


def train_file():
    from _kit import gate
    return osp.join(osp.dirname(_with_main(gate.lock_file)), 'land-train.json')


def train_state(fn=None):
    """Read or lock-update `land-train.json` `{boarded, run, stopped, trains}`."""
    f = train_file()
    if fn is None:
        s = jsonio.read_json(f) if osp.exists(f) else None
        return s if isinstance(s, dict) else {}
    with locks.locked(f):
        s = jsonio.read_json(f) if osp.exists(f) else None
        s = s if isinstance(s, dict) else {}
        r = fn(s)
        jsonio.write_atomic(f, json.dumps(s, indent=1))
    return r


def train_order(entries):
    """Order boarded train entries by dependency edges (-After) and boarding timestamp."""
    left, out = sorted(entries, key=lambda e: str(e.get('at') or '')), []
    names = {e.get('branch') for e in left}
    while left:
        done = {e.get('branch') for e in out}
        e = next((x for x in left if all(d in done or d not in names for d in x.get('after') or [])), left[0])
        out.append(e)
        left.remove(e)
    return out


def next_train(entries):
    """The next train: an -Alone entry rides first and by itself (a split or rename), else every boarded entry in train order."""
    order = train_order(entries)
    alone = [e for e in order if e.get('alone') or e.get('impactOk')]   # an owner skip covers its own files only: never one push with others
    return alone[:1] or order


def train_bisect(kept, failed, touches, retest):
    """Find-KitTrainCulprit: the branch whose commits make the failed areas fail. Suspects = kept entries touching a failed area
    (touches(e) -> areas); binary search on suspect prefixes (the others always in); retest(entries, areas) -> areas still failing.
    None: the suspects-free train fails too (main red or a test no branch touches): nobody is bounced."""
    sus = [e for e in kept if set(touches(e)) & set(failed)]
    base = [e for e in kept if e not in sus]
    if not sus:
        return None
    lo, hi = 0, len(sus)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if retest([e for e in kept if e in base or e in sus[:mid]], failed):
            hi = mid
        else:
            lo = mid
    if hi == 1 and retest(base, failed):   # the first suspect blamed: prove the train without it passes
        return None
    return sus[hi - 1]


def land_waiting(agent='', session=''):
    """Return True if agent/session is currently queued/boarded on land, else the stamp of its last completed land wait (or '')."""
    from _kit import gate

    def hit(x):
        return x.get('session') == session if session else bool(agent) and x.get('agent') == agent
    try:
        st = _with_main(gate.lock_state)
    except Exception:
        st = {}
    s = train_state()
    if any(hit(x) for x in [w for w in st.get('waiting') or [] if w.get('lock') == LAND] + ([] if s.get('stopped') and not s['stopped'].get('transient') else list(s.get('boarded') or []))):
        return True
    h = (st.get('held') or {}).get(LAND)
    ends = [str(h.get('at') or '')] if h and hit(h) else []
    ends += [str(x.get('at') or '') for t in s.get('trains') or [] for x in t.get('branches') or [] if hit(x)]
    return max(ends) if ends else ''


def land_busy():
    """(dirs, branches) the train owns: boarded worktrees and branches, and the train worktree while its conductor lives (orphan sweep skips them)."""
    s = train_state()
    b = list(s.get('boarded') or [])
    dirs = {osp.normcase(osp.abspath(e['dir'])) for e in b if e.get('dir')}
    brs = {e.get('branch') for e in b} | ({TRAIN_BRANCH} if b else set())
    if proc.pid_alive((s.get('run') or {}).get('pid'), (s.get('run') or {}).get('start')):
        dirs.add(osp.normcase(osp.abspath(train_dir())))
        brs.add(TRAIN_BRANCH)
    return dirs, brs


def train_dir():
    return osp.join(paths.wt_kit_root(main_root()), 'land-train-' + osp.basename(main_root()))


def train_lines():
    """Format current land-train conductor status, boarded queue, and recent landed/bounced results."""
    s = train_state()
    out, r = [], s.get('run') or {}
    if s.get('stopped'):
        out.append(f"TRAIN STOPPED {util.hhmm(s['stopped'].get('at'))}: {s['stopped'].get('why')} (fix main, then bossy.py land conduct; a stale BOARDED entry: land unboard [-Agent])")
    if r and proc.pid_alive(r.get('pid'), r.get('start')):
        pa = util.parse_at(r.get('phaseAt')) if r.get('phaseAt') else None   # a silent phase shows its age (a 45 min hang looked like a fresh one)
        out.append(f"TRAIN running since {util.hhmm(r.get('at'))}: {r.get('phase')}" + (f" ({round((util.now() - pa).total_seconds() / 60)} min)" if pa else '')
                   + f": {', '.join(r.get('branches') or [])}")
    out += [f"BOARDED #{i + 1} {e.get('agent')} {e.get('branch')} {str(e.get('head'))[:8]} since {util.hhmm(e.get('at'))}"
            for i, e in enumerate(train_order(s.get('boarded') or []))]
    seen, res = {e.get('branch') for e in s.get('boarded') or []}, []
    for t in reversed((s.get('trains') or [])[-3:]):   # one line per branch, the newest: a wait on its branch never wakes on an older result (learny-5 p1)
        for x in t.get('branches') or []:
            if x.get('branch') not in seen:
                seen.add(x.get('branch'))
                res.append(f"{x.get('result')} {x.get('branch')} {x.get('sha') or x.get('why') or ''}"
                           + (' (author run reused: ' + ','.join(x['reused']) + ')' if x.get('reused') else '')
                           + f" ({util.hhmm(t.get('at'))}, {t.get('minutes')} min)")
    return out + res[::-1]


def lander_red(dir_, br, after=()):
    """(red areas, files without a receipt) of the worktree's HEAD: what its own pre-push would ask before a solo push. -After producers:
    only the files of the branch's own commits (a boarded producer's commits passed its own land board)."""
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=dir_)
    boarded = {x.get('branch'): x.get('head') for x in train_state().get('boarded') or []}
    heads = [boarded[b] for b in after if b and boarded.get(b)]   # a boarded producer's head (train_build drops the same commits); else the full diff
    if mb and heads:
        pf = sorted(set(_git('-c', 'core.quotepath=off', 'log', '--format=', '--name-only', '--no-renames', 'HEAD', f'^{mb}', *[f'^{h}' for h in heads], root=dir_)[1]))
    else:
        pf = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', mb, 'HEAD', root=dir_)[1] if mb else []
    pb = {f: '' for f in pf} | _blobs('HEAD', pf, dir_)
    if not pf:
        return [], ['(nothing ahead of origin/main)']
    _, need, f_area, miss = receipt_cover(br, pb)
    tree = _git1('rev-parse', 'HEAD^{tree}', root=dir_)
    red = _red_areas(dir_, need, f_area, tree) if need else []
    if red:   # kit_tests.py reuses a pass for an area the tree's changes do not touch: the same rule lets the train board it
        ok = reusable_areas(dir_, red, tree, br)
        red = [a for a in red if a not in ok]
    return red, miss


def land_wait_line(br):
    """The line land board prints before its checks: who holds kit-land and what the train does (a call never sits silent)."""
    from _kit import gate, locks
    hd = (_with_main(lambda: land_line(gate.lock_state())) or [None])[0]
    r = train_state().get('run') or {}
    who = f"kit-land held by {hd.get('holder')} ({hd.get('branch')}) since {util.hhmm(hd.get('at'))}" if hd else 'kit-land free'
    run = f"; train {r.get('phase')}" if proc.pid_alive(r.get('pid'), r.get('start')) else ''
    busy = '; land-train.json locked by another process' if locks.lock_held(train_file()) else ''
    return f'LAND WAITING {br}: checking impact receipts and green areas; {who}{run}{busy}'


def land_board(agent, session, dir_, br, after, alone):
    """Board a clean, green-tested kit/* branch onto the land train and start conductor if idle."""
    if _git('status', '--porcelain', '-uno', root=dir_)[1]:
        print(f'LAND NOT READY {br}: uncommitted changes: crafty.py wt commit first')
        return 1
    print(land_wait_line(br), flush=True)
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=dir_)
    terms = [t for t in os.environ.get('KIT_ORG_TERMS', '').split(',') if t.strip()] or list(notes.org_terms())
    org = notes.commit_org_terms(_git('rev-list', f'{mb}..HEAD', root=dir_)[1] if mb else [], terms, root=dir_)
    if org:   # the train's push would refuse it (pre-push ORG TERM): refused here, before it boards
        print(f'LAND NOT READY {br}: {len(org)} org term(s) in its commits (the pre-push gate refuses them):', *org[:6], sep='\n  ')
        print('Remove them (reword or squash the commits), then land board again')
        return 1
    ok = os.environ.get('KIT_IMPACT_OK', '')   # the owner's skip rides with the entry: the train's push carries it (impact_gate)
    if ok and not impact_ok_answered(ok):
        print(f'LAND NOT READY {br}: KIT_IMPACT_OK={ok} names no answered owner decision (bossy.py decide ask, the owner answers)')
        return 1
    red, miss = ([], [] if mb and _git1('rev-list', '--count', f'{mb}..HEAD', root=dir_) not in ('', '0') else ['(nothing ahead of origin/main)']) if ok \
        else lander_red(dir_, br, after)
    if miss or red:
        print(f"LAND NOT READY {br}: {f'no impact receipt for {len(miss)} file(s) ({chr(44).join(miss[:4])})' if miss else ''}"
              f"{'; ' if miss and red else ''}{f'area(s) {chr(44).join(red)} not green on HEAD' if red else ''}: "
              f'python -X utf8 {dir_}/kitlib/tests/kit_tests.py (its pick) on the committed HEAD, then land board again')
        return 1
    head = _git1('rev-parse', 'HEAD', root=dir_)
    e = dict(agent=agent, session=session, branch=br, dir=osp.abspath(dir_), head=head, after=[x for x in after if x], alone=bool(alone),
             at=paths.kit_stamp(), run=os.environ.get('KIT_RUN', ''), **({'impactOk': ok} if ok else {}))

    def put(s):
        b = [x for x in s.get('boarded') or [] if x.get('branch') != br]
        old = next((x for x in s.get('boarded') or [] if x.get('branch') == br), None)
        if old:
            e['at'] = old.get('at') or e['at']   # a re-board keeps its place
        s['boarded'] = b + [e]
        return [x.get('branch') for x in train_order(s['boarded'])].index(br) + 1
    pos = train_state(put)
    if [x for x in update_land('status') if x.get('session') == session]:   # leave the solo line: the train holds the lock for it
        update_land('release', agent, session)
    started = ensure_conductor()
    stp = train_state().get('stopped')
    if stp:
        print(f"LAND BOARDED #{pos} {br} {head[:8]} on a STOPPED train ({stp.get('why')}): tell the coordinator; your wait counts as step time until it runs")
        return 3
    print(f'LAND BOARDED #{pos} {br} {head[:8]}{started}: the train lands it; leave this worktree as is. End your turn or keep working elsewhere:'
          ' a board msg brings LANDED <sha> (then crafty.py wt remove -Session <yours>) or BOUNCED <why> (fix, test, land board again); land status shows the train')
    print(f'  wait: bossy.py land wait -Branch {br} -Agent {agent} with run_in_background, then end your turn: its exit wakes you (0 LANDED,'
          ' 1 BOUNCED, 4 cap); no Monitor or poll')
    return 0


def on_main(e, root):
    """True: every commit of the boarded entry is on origin/main already: same patch, or (re-made by a rebase onto a moved main)
    a main commit since the merge-base with the same subject and files."""
    h = e.get('head')
    if not h or _git('cat-file', '-e', f'{h}^{{commit}}', root=root)[0]:
        return False
    if not _git('merge-base', '--is-ancestor', h, 'origin/main', root=root)[0]:
        return True
    c, out = _git('cherry', 'origin/main', h, root=root)
    if not c and out and all(x.startswith('-') for x in out):
        return True
    base = _git1('merge-base', h, 'origin/main', root=root)

    def commits(ref):
        rows = []
        for ln in _git('-c', 'core.quotepath=off', 'log', '--no-merges', '--format=@@%s', '--name-only', f'{base}..{ref}', root=root)[1] if base else []:
            if ln.startswith('@@'):
                rows.append([ln[2:], set()])
            elif rows:
                rows[-1][1].add(ln.strip())
        return {(s, frozenset(f)) for s, f in rows}
    mine = commits(h)
    return bool(mine) and mine <= commits('origin/main')


def drop_landed():
    """Remove boarded entries whose commits are on origin/main; -> the dropped entries."""
    root = main_root()
    _git('fetch', '-q', 'origin', root=root, timeout=180)   # param-ok: hang bound
    gone = [e for e in train_state().get('boarded') or [] if on_main(e, root)]
    tid = paths.kit_stamp()
    for e in gone:   # a LANDED row: a land wait on it ends LANDED, never NOT BOARDED
        train_record(tid, util.now(), e, result='LANDED', sha=str(e.get('head') or '')[:12], why='already on origin/main')
    return gone


def land_unboard(agent='', why=''):
    """land unboard: -Agent drops that agent's entries (each a BOUNCED line with the why, its owner messaged); none drops entries
    already on origin/main. An empty train loses its stop."""
    gone = drop_landed()
    if agent:
        r = train_state().get('run') or {}
        live = set(r.get('branches') or []) if proc.pid_alive(r.get('pid'), r.get('start')) else set()   # the running train pushes its own list

        def take(s):
            out = [x for x in s.get('boarded') or [] if x.get('agent') == agent and x.get('branch') not in live]
            s['boarded'] = [x for x in s.get('boarded') or [] if x not in out]
            return out
        took, tid = train_state(take), paths.kit_stamp()
        for e in took:   # never silent: land status and the owner see who dropped it and why
            msg = f"unboarded by land unboard -Agent {agent} ({why or 'no -Text given'}): fix, rebase on origin/main, land board again"
            train_record(tid, util.now(), e, result='BOUNCED', why=msg)
            _notify(e, f"BOUNCED {e.get('branch')}: {msg}")
        gone += took
        for x in [x for x in train_state().get('boarded') or [] if x.get('agent') == agent]:
            print(f"LAND BUSY {x.get('branch')}: in the running train ({r.get('phase')}); unboard after it ends")
    cleared = train_state(lambda s: bool(s.pop('stopped', None)) if not s.get('boarded') else False)
    for e in gone:
        print(f"LAND UNBOARDED {e.get('branch')} {str(e.get('head'))[:8]} ({e.get('agent')})")
    print(f"{len(gone)} unboarded{'; train stop cleared (nothing boarded)' if cleared else ''}")
    return 0


def ensure_conductor():
    """Ensure detached `land conduct` conductor process is running unless train is stopped or empty."""
    s = train_state()
    r, stp = s.get('run') or {}, s.get('stopped') or {}
    t_stop = util.parse_at(stp.get('at'))
    held = stp and not (stp.get('transient') and t_stop and (util.now() - t_stop).total_seconds() > util.fparam('kitTests.trainNetRetryMinutes') * 60)   # a network stop resumes by itself
    if os.environ.get('KIT_TESTS_SNAPSHOT') or held or not s.get('boarded') or proc.pid_alive(r.get('pid'), r.get('start')):
        return ''
    lf = osp.join(main_path('logs'), 'land-train.log')
    os.makedirs(osp.dirname(lf), exist_ok=True)
    cmd = [proc.python_exe(), '-X', 'utf8', osp.join(main_root(), 'kitlib', 'bossy', 'bossy.py'), 'land', 'conduct']
    with open(lf, 'a', encoding='utf-8') as log_fh:
        for brk in ([subprocess.CREATE_BREAKAWAY_FROM_JOB] if os.name == 'nt' else []) + [0]:   # out of the caller's job: outlives its shell
            try:
                proc.spawn_hidden(cmd, group=os.name != 'nt', extra=brk, cwd=main_root(), stdin=subprocess.DEVNULL, stdout=log_fh,
                                  stderr=subprocess.STDOUT, env=dict(os.environ, **{CONDUCTOR_ENV: '1'}))
                break
            except OSError:   # a job that forbids breakaway
                continue
        else:
            return f' (conductor NOT started: spawn failed, see {lf})'
    return ' (conductor started)'


CONDUCTOR_ENV = 'KIT_LAND_CONDUCTOR'   # set on the detached conductor only: a hand-run `land conduct` starts one instead


def conduct_detached():
    """bossy.py land conduct by hand ('fix, then land conduct'): clear the stop, start the detached conductor (its output goes to
    land-train.log, it outlives the caller's capped shell); a live one is left alone."""
    r = train_state().get('run') or {}
    if proc.pid_alive(r.get('pid'), r.get('start')):
        print(f"LAND CONDUCTOR running (pid {r.get('pid')}, {r.get('phase')}): land status shows it")
        return 0
    stp = train_state(lambda s: s.pop('stopped', None)) or {}
    started = ensure_conductor()
    cleared = f" (cleared stop: {stp.get('why')})" if stp else ''
    print(f"LAND CONDUCTOR{started or ': nothing boarded'}{cleared}; log {osp.join(main_path('logs'), 'land-train.log')}")
    return 0


def _say(*a):
    print(paths.kit_stamp(), *a, flush=True)


def _phase(p, branches=None):
    def put(s):
        r = s.setdefault('run', {})
        if r.get('phase') != p or not r.get('phaseAt'):   # the 20 s kit-land poll re-sets the same phase: keep its age
            r.update(phase=p, phaseAt=paths.kit_stamp())
        if branches is not None:
            s['run']['branches'] = branches
    train_state(put)
    _say('phase', p)


def _notify(e, text):
    from crafty.lib import supervise_report
    send = supervise_report.send_board_msg
    for to in dict.fromkeys([e.get('agent'), 'coordinator']):
        try:
            send(TRAIN_AGENT, to, text, 'note', 'kit-land')
        except Exception as x:
            _say(f'not messaged {to}: {x}')


def conduct():
    """Detached land-train loop acquiring kit-land, merging boarded branches, running red tests, bisecting on failure, and pushing."""
    me = dict(pid=os.getpid(), start=proc.pid_start(os.getpid()), at=paths.kit_stamp(), phase='start')

    def claim(s):
        r = s.get('run') or {}
        if r.get('pid') != me['pid'] and proc.pid_alive(r.get('pid'), r.get('start')):
            return False
        s['run'] = me
        s.pop('stopped', None)
        return True
    if not train_state(claim):
        print('land conduct: another conductor runs')
        return 0
    os.environ.pop(CONDUCTOR_ENV, None)   # its children (kit_tests, git push) are not the conductor
    sess = f'{TRAIN_AGENT}-{me["pid"]}'
    try:
        while True:
            for e in drop_landed():
                _notify(e, f"UNBOARDED {e['branch']}: its commits are on origin/main already; crafty.py wt remove -Dir {e.get('dir')} -Session {e.get('session') or '<yours>'}")
            boarded = train_state().get('boarded') or []
            if not boarded:
                return 0
            train = next_train(boarded)
            first = min(str(e.get('at') or '') for e in boarded)
            update_land('take', TRAIN_AGENT, sess, TRAIN_BRANCH, train_dir(), pid=me['pid'], at=first)
            while True:
                line = update_land('status')
                pos = next((i for i, x in enumerate(line) if x.get('session') == sess), -1)
                if pos == 0:
                    break
                _phase(f'waiting for kit-land (#{pos + 1})', [e['branch'] for e in train])
                time.sleep(20)   # param-ok: local poll step
            try:
                if not run_train(train):
                    return 1
            except Exception as x:   # stopped, so the finally below never respawns into the same crash
                why = f'conductor crashed: {x!r}'[:300]   # bound before the lambda: pyflakes reads x in a closure as undefined
                train_state(lambda s: s.update(stopped=dict(at=paths.kit_stamp(), why=why)))
                raise
            finally:
                update_land('release', TRAIN_AGENT, sess)
    finally:
        train_state(lambda s: s.pop('run', None) if (s.get('run') or {}).get('pid') == me['pid'] else None)
        if train_state().get('boarded'):   # boarded after the last look: the next conductor takes it (none while stopped)
            ensure_conductor()


def _train_wt():
    d, main = train_dir(), main_root()
    if not osp.isdir(d):
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(main, 'kitlib', 'crafty', 'crafty.py'), 'wt', 'new', '-Repo', main, '-Branch', TRAIN_BRANCH,   # param-ok: hang bound
                                             '-Target', 'main', '-Name', osp.basename(d).replace('-' + osp.basename(main), '')], timeout=600)
        if not osp.isdir(d):
            _say('crafty wt new failed, plain worktree:', (r.out or '')[-300:])
            _git('worktree', 'add', '-B', TRAIN_BRANCH, d, 'origin/main', root=main, timeout=600)   # param-ok: hang bound
    return d


def _map_blind(text):
    """text with its Sections: map line numbers (first 40 lines, the map line and its wraps only) as L0: two maps then differ only
    where a section changed (LAND-SECT)."""
    lines, on = text.split('\n'), False
    for i, ln in enumerate(lines[:40]):
        on = re.search(r'Sections:\s*L\d', ln) is not None or (on and lines[i - 1].rstrip().endswith('·') and re.match(r'\s*(?:#|//)?\s*L\d+(?:-\d+)? ', ln) is not None)
        if on:
            lines[i] = re.sub(r'\bL\d+(?:-\d+)?(?= )', 'L0', ln)
    return '\n'.join(lines)


def _merge_maps(wt):
    """Resolve each conflicted file by a 3-way merge of its stages with map line numbers blinded; False: a conflict outside the maps."""
    fs = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--diff-filter=U', root=wt)[1]
    for f in fs:
        tmp = (_git('checkout-index', '--stage=all', '--temp', '--', f, root=wt)[1] or ['.'])[0].split('\t')[0].split()
        tmp = [osp.join(wt, x) if x != '.' else '' for x in tmp]
        try:
            if len(tmp) != 3 or '' in tmp:   # added or deleted on one side: no base to merge
                return False
            for x in tmp:
                with open(x, 'rb') as fh:
                    t = _map_blind(fh.read().decode('utf-8', 'surrogateescape'))
                with open(x, 'wb') as fh:
                    fh.write(t.encode('utf-8', 'surrogateescape'))
            if _git('merge-file', '-q', tmp[1], tmp[0], tmp[2], root=wt)[0]:   # ours <- base -> theirs, in place
                return False
            os.replace(tmp[1], osp.join(wt, f))
        finally:
            for x in tmp:
                if x and osp.exists(x):
                    os.remove(x)
        _git('add', '--', f, root=wt)
    return bool(fs)   # none: the merge failed for another reason


def _fix_maps(wt, pre):
    """Regenerate the Sections: maps of the files changed since pre with the train tree's kitbag (a clean merge can leave a map stale);
    False: the fixer failed."""
    kb = osp.join(wt, 'kitlib', 'bossy', 'kitbag.py')
    fs = [osp.join(wt, f) for f in _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--diff-filter=AM', pre, root=wt)[1] if re.search(r'\.(py|js|mjs|md)$', f)]
    if not fs or not osp.isfile(kb):
        return True
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', kb, 'sections', '--fix', *fs], cwd=wt, timeout=300)   # param-ok: hang bound
    _git('add', '-u', root=wt)
    return r.code in (0, 1)   # 1: problems the fixer cannot fix (lint names them); else it crashed or hung


def train_squash(wt, e, revs):
    """Apply the entry's net diff as one commit (LAND-NET: an edit the branch undid later never conflicts), map conflicts merged blind,
    maps regenerated; -> (code, git lines). Nothing left to apply (all on main already): no commit, code 0."""
    pre = _git1('rev-parse', 'HEAD', root=wt)
    c, o = _git('merge', '--squash', e['head'], root=wt, timeout=300)   # param-ok: hang bound
    if c and not _merge_maps(wt):
        return c, o
    if not _fix_maps(wt, pre) and c:   # a blind map left as L0
        return 1, ['kitbag.py sections --fix failed on the train tree']
    if not _git('diff', '--cached', '--quiet', root=wt)[0]:
        return 0, []
    msg = '\n\n'.join(dict.fromkeys(x.strip() for x in proc.git(wt, 'log', '--reverse', '--format=%B%x00', *revs[-1:], f'^{revs[0]}^').out.split('\0') if x.strip()))
    return _git('commit', '-q', '--no-verify', f"--author={_git1('log', '-1', '--format=%an <%ae>', e['head'], root=wt)}", '-m', msg, root=wt)


def train_build(wt, entries):
    """Reset the train worktree to origin/main, cherry-pick each entry's commits in order, else apply its net diff (train_squash);
    -> [(entry, why)] bounced (conflicts)."""
    _git('cherry-pick', '--abort', root=wt)
    _git('checkout', '-q', '-f', '-B', TRAIN_BRANCH, 'origin/main', root=wt)
    out, on = [], []
    for e in entries:
        base = _git1('merge-base', e['head'], 'origin/main', root=wt)
        own = [f'^{base}'] + [f'^{h}' for h in on] + [e['head']]   # a branch stacked on an earlier train branch (-After): only its own commits
        if _git('rev-list', '--merges', *own, root=wt)[1]:
            out.append((e, 'a merge commit in the branch: rebase it linear'))
            continue
        pre = _git1('rev-parse', 'HEAD', root=wt)
        revs = _git('rev-list', '--reverse', *own, root=wt)[1]
        c, o = _git('cherry-pick', '--allow-empty', '--empty=drop', *revs, root=wt, timeout=300) if revs else (0, [])   # drop: a producer's commit already on main; param-ok: hang bound
        if c:
            _git('cherry-pick', '--abort', root=wt)   # back to the train before this branch
            c, o = train_squash(wt, e, revs)
        elif revs:
            _fix_maps(wt, pre)
            if _git('diff', '--cached', '--quiet', root=wt)[0]:
                _git('commit', '-q', '--no-verify', '--amend', '--no-edit', root=wt)
        if c:
            _git('reset', '-q', '--hard', pre, root=wt)   # back to the train before this branch
            out.append((e, f"conflict applying its commits and its net diff onto origin/main + the train ({(o or [''])[-1][:160]}): rebase on origin/main, fix, land board again"))
            continue
        on.append(e['head'])
        e['tip'] = _git1('rev-parse', 'HEAD', root=wt)
        e['commits'] = _git('rev-list', f"{pre}..{e['tip']}", root=wt)[1]   # its train shas: a pre-push line naming one blames this branch
        e['files'] = _git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', pre, e['tip'], root=wt)[1]
    return out


def train_areas(wt, local=False):
    """(red areas, {file: areas}) of the train tree: the impact pick (receipt for kit/train) minus areas green on a tree no change touches,
    plus every area the pre-push gate will call red for this tree (receipt_cover's per-blob need: a pass one branch ran alone does not count).
    Runs the train tree's own copy (a subprocess; local: this one), as its pre-push hook does: a boarded edit of the gate counts."""
    if not local:
        code = ('import json, sys; sys.path[:0] = [sys.argv[1]]; from bossy.lib import kit_admin as k; '
                'print(json.dumps(k.train_areas(sys.argv[2], local=True)))')
        r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', '-c', code, osp.join(wt, 'kitlib'), wt], cwd=wt, timeout=1200)   # param-ok: hang bound
        try:
            red, f_area = json.loads((r.out or '').strip().splitlines()[-1])
            return red, f_area or {}
        except (ValueError, TypeError, IndexError):
            _say('train-tree area pick failed:', (r.err or r.out or '')[-300:])
            return None, {}
    r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(wt, 'kitlib', 'bossy', 'kitbag.py'), 'flow', wt, '--impact-diff', '--json'], timeout=900)   # param-ok: hang bound
    try:
        need = json.loads(r.out or '{}').get('areas') or []
    except ValueError:
        need = None
    rc = (branch_receipts(TRAIN_BRANCH) or [{}])[-1]
    f_area = rc.get('fileAreas') or {}
    if need is None:
        return None, f_area
    tree = _git1('rev-parse', 'HEAD^{tree}', root=wt)
    red = _red_areas(wt, need, f_area, tree)
    _, p_need, p_area, _ = receipt_cover(TRAIN_BRANCH, push_blobs(_git1('rev-parse', 'origin/main', root=wt), 'HEAD', root=wt))
    return red + [a for a in _red_areas(wt, p_need, p_area, tree) if a not in red], f_area


class TrainStop(Exception):
    """No test result (kit_tests queued 3 times, crashed, hung twice): the train stops, nobody is bounced; transient: it resumes by itself."""
    def __init__(self, why, transient=False):
        super().__init__(why)
        self.transient = transient


def train_test(wt, areas):
    """Run the areas in chunks of kitTests.maxAreas (rule-full-near) through kit_tests.py; -> the failed ones (TrainStop: no result).
    The train's turn holds the test slot queue (_kit/test_slots.py train_hold): agent runs wait between its chunks too."""
    from _kit import test_slots
    with test_slots.train_hold(test_slots.root(wt)):
        return _train_chunks(wt, areas)


def _train_chunks(wt, areas):
    areas, failed = list(areas), set()
    n = max(1, int(util.fparam('kitTests.maxAreas', 10)))
    cap = util.fparam('kitTests.trainChunkMinutes')
    qmax = float(os.environ.get('KIT_TESTS_QUEUE_MINUTES') or 60)   # the kill bounds the run, never kit_tests' own queue wait (exit 3)
    for i in range(0, len(areas), n):
        part, hung, queued = areas[i:i + n], 0, 0
        while True:   # exit 3 (queued): up to 3 tries; a hang (tree killed): one more run
            _phase(f"test {','.join(part)}")
            r = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(wt, 'kitlib', 'tests', 'kit_tests.py'), '--area', ','.join(part)], cwd=wt, timeout=(cap + qmax) * 60)
            err = '\n'.join((r.err or '').splitlines()[-8:]) if r.code else ''
            _say(f'kit_tests exit {r.code}:', '\n'.join((r.out or '').splitlines()[-8:]), *(['\nstderr:', err] if err else []))
            if r.timed_out:
                hung += 1
                if hung >= 2:   # a hang that repeats on every resume needs a person: the second stop in a row is not transient
                    stops = train_state(lambda s: s.update(hangStops=int(s.get('hangStops') or 0) + 1) or s['hangStops'])
                    raise TrainStop(f"kit_tests.py --area {','.join(part)} hung past kitTests.trainChunkMinutes ({util._num(cap)} min) twice: process tree killed", transient=stops < 2)
                _notify({'agent': 'coordinator'}, f"TRAIN chunk {','.join(part)} hung past kitTests.trainChunkMinutes ({util._num(cap)} min): process tree killed, running it once more")
                continue
            queued += r.code == 3
            if r.code != 3 or queued >= 3:
                break
        recs = area_recs()[-20:]   # a torn row is skipped, never a TRAIN STOPPED
        rec = next((x for x in reversed(recs) if x.get('branch') == TRAIN_BRANCH and isinstance(x.get('areas'), dict) and set(part) <= set(x['areas'])), None)
        if rec:
            train_state(lambda s: s.pop('hangStops', None))
        if r.code not in (0, 1) or not rec:
            tail = next((x for x in (r.out or '').splitlines() if x.startswith('TREE-MOVED')), '')[:200] or (err.splitlines() or [''])[-1][:200]
            raise TrainStop(f"kit_tests.py --area {','.join(part)}: exit {r.code}, no area record{f' ({tail})' if tail else ''} (see {osp.join(main_path('logs'), 'land-train.log')})")
        failed |= {a for a in part if rec['areas'].get(a) != 'pass'}
    return failed


TRANSIENT_PUSH = re.compile(r'Could not resolve host|Failed to connect|Connection (timed out|reset|refused)|Operation timed out|'
                            r'remote end hung up|early EOF|RPC failed; (HTTP 5\d\d|curl (18|55|56))|\b(SSL|TLS)\b.*(handshake|connect)|returned error: 5\d\d', re.I)
PUSH_BACKOFF_SEC = (30, 90, 240)


def gate_areas(text):
    """The kit-test areas a refused push's IMPACT line names (impact_gate: 'no green kit-tests run of this tree for area(s) a, b:')."""
    m = re.search(r'for area\(s\) ([\w, -]+?):', text or '')
    return [a.strip() for a in m.group(1).split(',') if a.strip()] if m else []


def gate_culprits(text, kept):
    """{branch: [pre-push lines]} for a refusal whose 'ORG TERM commit <sha> adds' line names a train commit a kept entry brought,
    or whose ORG PATH / LOCAL FILE line names a file it changes; a tree-wide ORG TERM <path> line or one no entry owns blames nobody."""
    out = {}
    for ln in (x.strip() for x in (text or '').splitlines()):
        m = re.match(r'^(?:ORG TERM\s+commit ([0-9a-f]{7,40}) adds|(?:ORG PATH|LOCAL FILE)\s+(\S+) is )', ln)
        if not m:
            continue
        for e in kept:
            if (m.group(1) and any(c.startswith(m.group(1)) for c in e.get('commits') or [])) or (m.group(2) and m.group(2) in (e.get('files') or [])):
                out.setdefault(e['branch'], []).append(ln)
                break
    return out


def train_impact_ok(kept, red, f_area):
    """(KIT_IMPACT_OK for the push, red areas left): a boarded entry's owner skip (land board under KIT_IMPACT_OK) drops the areas its files pick."""
    oks = [e for e in kept if e.get('impactOk')]
    skip = {a for e in oks for f in e.get('files') or [] for a in f_area.get(f) or []}
    return (oks[0]['impactOk'] if oks else ''), [a for a in red if a not in skip]


def touches(root, a, files, f_area):
    """Whether any of files touches area a by the push gate's rule (_red_areas on_tree: mapped, the area's test, shared test code, named)."""
    return bool(files) and bool(_red_areas(root, [a], f_area, '-', recs=[{'tree': '+', 'areas': {a: 'pass'}}], diff=lambda t1, t2: (0, list(files))))


def train_reuse(wt, kept, red, f_area, recs=None):
    """(red areas left, {branch: areas}) owner 2026-12-11: an area one boarded branch alone touches is not run again when its author ran it
    green on the boarded head (same sha: a rebase or new commit runs it); a receipt row (fromAreas: old readers skip it) lets the train's pre-push count it."""
    recs = area_recs() if recs is None and red else recs or []
    left, used = [], {}
    for a in red:
        by = [e for e in kept if touches(wt, a, e.get('files') or [], f_area)]
        if len(by) == 1 and a in head_passes(by[0].get('head'), by[0]['branch'], recs):
            used.setdefault(by[0]['branch'], []).append(a)
        else:
            left.append(a)
    if used:
        heads = {e['branch']: e.get('head') for e in kept if e['branch'] in used}
        util.append_jsonl(osp.join(main_path('logs'), 'kit-tests-areas.jsonl'), {
            'at': paths.kit_stamp(), 'tree': _git1('rev-parse', 'HEAD^{tree}', root=wt), 'clean': True, 'branch': TRAIN_BRANCH,
            'areas': {}, 'fromAreas': {a: 'pass' for v in used.values() for a in v}, 'from': heads})
        for b, v in used.items():
            _say(f"reuse {b} {str(heads[b])[:12]}: the author's green run of this head, area(s) {','.join(v)} not run again")
    return left, used


def train_push(wt, impact_ok=''):
    """git push origin HEAD:main (impact_ok: KIT_IMPACT_OK for its pre-push); a network error (TRANSIENT_PUSH) retries after each PUSH_BACKOFF_SEC wait; -> the last result."""
    env = dict(os.environ, KIT_IMPACT_OK=impact_ok) if impact_ok else None
    for wait in (*PUSH_BACKOFF_SEC, None):
        r = proc.run_exe('git', ['-C', wt, 'push', 'origin', 'HEAD:main'], timeout=600, env=env)   # param-ok: hang bound
        if not r.code or wait is None or not TRANSIENT_PUSH.search((r.out or '') + (r.err or '')):
            return r
        _say(f'push: network error, retry in {wait} s:', ((r.out or '') + (r.err or '')).strip()[-200:])
        time.sleep(wait)
    return r


def train_record(tid, t0, e, **row):
    """The entry leaves the boarded list and joins train tid's record in one write (its wait ends here; land status shows it)."""
    row = dict(branch=e['branch'], agent=e.get('agent'), session=e.get('session'), at=paths.kit_stamp(), **row)

    def put(s):
        s['boarded'] = [x for x in s.get('boarded') or [] if not (x.get('branch') == e['branch'] and x.get('head') == e.get('head'))]   # a re-board stays
        if isinstance(s.get('run'), dict):   # land status lists only the branches still riding
            s['run']['branches'] = [b for b in s['run'].get('branches') or [] if b != e['branch']]
        ts = list(s.get('trains') or [])
        if not ts or ts[-1].get('id') != tid:
            ts.append(dict(id=tid, at=tid, branches=[]))
        ts[-1]['branches'].append(row)
        ts[-1]['minutes'] = round((util.now() - t0).total_seconds() / 60)
        s['trains'] = ts[-20:]
    train_state(put)


def run_train(train):
    """One train: build, test the red areas, retry once, bisect, bounce, push ff; False = stopped (main red, no test result, push refused)."""
    t0, wt, tid = util.now(), _train_wt(), paths.kit_stamp()
    kept = list(train)
    _phase('build', [e['branch'] for e in kept])
    _git('fetch', '-q', 'origin', root=main_root(), timeout=180)   # param-ok: hang bound

    def record(e, **row):
        train_record(tid, t0, e, **row)

    def bounce(e, why):
        kept.remove(e)
        record(e, result='BOUNCED', why=why)
        _notify(e, f"BOUNCED {e['branch']}: {why}")

    def stop(why, transient=False):
        train_state(lambda s: s.update(stopped=dict(at=paths.kit_stamp(), why=why, **({'transient': True} if transient else {}))))
        _notify({'agent': 'coordinator'}, f"TRAIN STOPPED: {why}; boarded branches stay; "
                + (f"it resumes by itself in {util._num(util.fparam('kitTests.trainNetRetryMinutes'))} min (supervise)" if transient else 'fix, then bossy.py land conduct'))
        return False

    def retest(entries, areas):
        return set(areas) if train_build(wt, entries) else train_test(wt, areas)
    pushes, retried = 0, set()
    while kept:   # flow: every pass bounces an entry, pushes, or counts a refusal (pushes > 2 stops)
        for e, why in train_build(wt, kept):
            bounce(e, why)
        if not kept:
            break
        _phase('pick areas')
        red, f_area = train_areas(wt)
        if red is None:
            return stop('the area pick (kitbag.py flow --impact-diff + the gate red set) failed on the train tree')
        ok, red = train_impact_ok(kept, red, f_area)
        red, reused = train_reuse(wt, kept, red, f_area)
        try:
            failed = train_test(wt, red) if red else set()
            again = [a for a in failed if a not in retried]
            if again:   # once per area: a pass now is flaky, said, never hidden
                retried |= set(again)
                still = train_test(wt, again)
                for a in set(again) - still:
                    _notify({'agent': 'coordinator'}, f'FLAKY kit-tests area {a}: failed, then passed on the same train tree (land train); quarantine or fix it')
                failed = (set(failed) - set(again)) | still
            c = None
            if failed:
                touches = lambda e: {a for f in e.get('files') or [] for a in f_area.get(f) or []}
                c = train_bisect(kept, failed, touches, retest)
        except TrainStop as x:
            return stop(str(x), x.transient)
        if failed:
            if c is None:
                return stop(f"area(s) {','.join(sorted(failed))} fail without any boarded branch touching them (main red?)")
            bounce(c, f"area(s) {','.join(sorted(failed))} fail with this branch in the train: python -X utf8 kitlib/tests/kit_tests.py --area {','.join(sorted(failed))} after a rebase")
            continue
        _phase('push')
        om = _git1('rev-parse', 'origin/main', root=wt)
        r = train_push(wt, ok)
        if r.code and TRANSIENT_PUSH.search((r.out or '') + (r.err or '')):   # the network stayed down: the train waits, nobody bounced
            return stop(f"push failed on the network after {len(PUSH_BACKOFF_SEC) + 1} tries: {((r.out or '') + (r.err or '')).strip()[-200:]}", transient=True)
        if r.code:
            pushes += 1
            _say('push refused:', (r.out or '') + (r.err or ''))
            owned = gate_culprits((r.out or '') + (r.err or ''), kept)
            if owned:   # org term / org path / local file: certain from this refusal, before any area retest
                for e in [x for x in list(kept) if x['branch'] in owned]:
                    bounce(e, f"push refused by the pre-push gate: {'; '.join(owned[e['branch']])[:400]}: fix, rebase on origin/main, land board again")
                pushes -= 1   # each pass bounces at least one kept entry: the loop ends
                continue
            gated = gate_areas((r.out or '') + (r.err or ''))
            if gated and pushes <= 2:   # the pre-push gate named areas: test them on this tree; red -> bisect every branch, bounce the culprit only
                try:
                    failed = train_test(wt, gated)
                    c = train_bisect(kept, failed, lambda e: set(failed), retest) if failed else None
                except TrainStop as x:
                    return stop(str(x), x.transient)
                if failed and c is None:
                    return stop(f"area(s) {','.join(sorted(failed))} fail on origin/main alone (main red): fix main, then bossy.py land conduct")
                if c:
                    bounce(c, f"area(s) {','.join(sorted(failed))} fail with this branch (pre-push gate): python -X utf8 kitlib/tests/kit_tests.py --area {','.join(sorted(failed))} after a rebase, then land board again")
                continue   # green now: the same tree pushes with its fresh records
            _git('fetch', '-q', 'origin', root=main_root(), timeout=180)   # param-ok: hang bound
            if pushes > 2 or _git1('rev-parse', 'origin/main', root=wt) == om:   # main did not move: a gate refused it
                return stop(f"push refused: {((r.out or '') + (r.err or '')).strip()[-300:]}")
            continue
        for e in kept:
            if _git1('rev-parse', 'HEAD', root=e['dir']) == e['head'] and not _git('status', '--porcelain', '-uno', root=e['dir'])[1]:
                _git('reset', '-q', '--keep', e['tip'], root=e['dir'])   # its branch now points at its landed commit: merged for cleanup
            record(e, result='LANDED', sha=e['tip'][:12], **({'reused': reused[e['branch']]} if e['branch'] in reused else {}))
            practice_capture.record_action('land', [e['branch']], e['tip'], a=e.get('agent'))
            _notify(e, f"LANDED {e['branch']} {e['tip'][:12]}: on origin/main; crafty.py wt remove -Dir {e['dir']} -Session {e.get('session') or '<yours>'}, report, board leave")
        for x in sync_mirrors(main_root()):   # KA9: every kit remote follows main at once, not at the next server sweep
            _say('mirror', x)
        try:   # the live clone follows main at once; held by a live run, supervise retries (upkeep.json 'not pulled')
            from bossy.lib import outcomes
            outcomes.upkeep(pull_only=True)
        except Exception as x:
            _say('live clone pull skipped:', str(x)[:120])
        break
    _say('train done', json.dumps((train_state().get('trains') or [{}])[-1]))
    return True


# ---- weekly tests: the full kit suite while nothing runs (supervise -AutoFix), else the essential set once per changed tree
def _green_lines():
    f = osp.join(paths.kit_path('cache'), 'kit-tests-green.txt')
    return (jsonio.read_text(f) or '').splitlines() if osp.exists(f) else []


def green_tree_date(tree):
    """Read recorded green-tree test date ('-' if undated, '' if unrecorded)."""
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
    ask = osp.join(osp.dirname(sf), 'kit-tests-ask.txt')   # written only by kit_tests.py --ask-full: no shared read-modify-write
    return dict(file=sf, log=osp.join(paths.kit_path('logs', create=True), 'kit-tests-full.txt'), s=jsonio.read_json(sf) if osp.exists(sf) else None,
                ask=ask, asked=((jsonio.read_text(ask) or '').strip() if osp.exists(ask) else ''))


def _answer_ask(fs, s):
    """The run started for the current ask ended: drop the ask (an older or essential run never answers it)."""
    if fs['asked'] and s.get('answers') == fs['asked']:
        try:
            os.remove(fs['ask'])
        except OSError:
            pass
        fs['asked'] = ''


def weekly_tests(idle):
    """Manage weekly full kit-tests execution and report finished run results for supervise."""
    kt = osp.join(_root(), 'kitlib', 'tests', 'kit_tests.py')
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
        from _kit import leases
        boot = leases.boot_time()
        st0 = util.parse_at(s.get('start'))
        if not tail and st0 and (queued or (boot and util.parse_at(boot) > st0)):   # cut by a restart or a full queue: due again at the next idle beat
            s['essAt' if ess else 'at'] = paths.kit_stamp('stored', st0 - datetime.timedelta(days=1))
            s['cut'] = 'queued' if queued else 'machine restart'
            if queued:
                out.append(f'kit tests ({kind}): skipped, queued behind another kit-tests run; due again at the next idle beat')
        elif tail.startswith('0 failure') and not any(x.startswith('TREE-MOVED') for x in log):   # a moved run's green holds for no tree
            if not ess:
                s['greenAt'] = s.get('start')
            s['essTree'] = str(s.get('tree') or '')
            _answer_ask(fs, s)
        else:
            _answer_ask(fs, s)
            out.append(f"kit tests ({kind}): {tail or 'no total (crashed)'}{' (TREE-MOVED: not counted)' if tail.startswith('0 failure') else ''}, {len([x for x in log if x.startswith('  [')])} failed check(s): {lf}")
        jsonio.write_atomic(sf, json.dumps(s, separators=(',', ':')))
    s = s if isinstance(s, dict) else {}
    if not idle or (s and proc.pid_alive(s.get('pid'), s.get('start'))):
        return out
    asked = fs['asked']   # kit_tests.py --ask-full: an owner-asked full run at this idle beat
    tree = _git1('rev-parse', 'HEAD^{tree}')   # an unchanged kit (its tree green-stamped) never reruns
    if tree and green_tree_date(tree) and not asked:
        return out
    retry, days = util.fparam('kitTests.retryHours', 24), util.fparam('kitTests.fullEveryDays', 7)

    def within(k, hours):
        t = util.parse_at(s.get(k))
        return bool(t) and (util.now() - t).total_seconds() / 3600 < hours
    if asked or (days > 0 and not within('greenAt', days * 24) and not within('at', retry)):
        kind = 'full'
    elif tree and tree != str(s.get('essTree') or '') and not (tree == str(s.get('tree') or '') and within('essAt', retry)):
        kind = 'essential'   # owner 2026-12-01: once per kit change, never by each agent
    else:
        return out
    cmd = [proc.python_exe(), '-X', 'utf8', kt, *(['--full'] if kind == 'full' else ['--set', 'essential']), '--detached']
    env = dict(os.environ, KIT_PRIORITY='background', KIT_TESTS_WIDE='idle')   # 'idle': wide even when the heartbeat runs in an agent session
    st = dict(at=paths.kit_stamp() if kind == 'full' else str(s.get('at') or ''), read=False, greenAt=str(s.get('greenAt') or ''), set=kind, tree=tree,
              essTree=str(s.get('essTree') or ''), essAt=paths.kit_stamp(), answers=asked)   # a full run's try counts for essential too; a cut asked run runs again
    try:
        os.makedirs(osp.dirname(lf), exist_ok=True)
        with open(lf, 'w', encoding='utf-8') as log_fh:   # the child keeps its own handle
            p = proc.spawn_hidden(cmd, group=os.name != 'nt', extra=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0), env=env,
                                  stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT)
        if os.name != 'nt':
            os.setpriority(os.PRIO_PROCESS, p.pid, 10)
        st.update(pid=p.pid, start=proc.pid_start(p.pid))
    except OSError as e:   # stamped: no retry every beat
        st['read'] = True
        _answer_ask(fs, st)   # no retry each beat; the owner asks again
        out.append(f'kit tests ({kind}): the run did not start ({e}); ' + ('ask again: kit_tests.py --ask-full' if asked else f'next try in {util._num(retry)} h (kitTests.retryHours)'))
    jsonio.write_atomic(sf, json.dumps(st, separators=(',', ':')))
    return out


def health_lines_full_tests():
    """Return SessionStart reminder line if full kit-tests run is overdue."""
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
_HOOK_STDIN_SEC = 2


def supervise_prefetch_state_lint():
    """Prefetch state/lint check outcome for supervise sweep."""
    from _kit import leases, net
    since = str(3 * int(leases.beat_minutes()))
    try:
        _STATE_LINT['run'] = net.start_exe(proc.python_exe(), ['-X', 'utf8', osp.join(_root(), 'kitlib', 'bossy', 'kitbag.py'), 'state', 'lint', '--json', '--since', since])
    except Exception:
        _STATE_LINT['run'] = None


def supervise_flags_state_lint(auto_fix=False):
    """Emit supervise flags for kit config/state lint failures."""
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
    """Return True if a path has unstaged working-tree edits so hooks never auto-stage user changes."""
    r = proc.run_exe('git', ['-C', root, 'status', '--porcelain', '--', path])
    return any(len(x) > 1 and x[1] != ' ' for x in str(r.out or '').splitlines())


def precommit():
    """Git pre-commit hook verifying lint, tools/sections sync, and impact coverage gates."""
    root = _root()
    if not proc.python_exe():
        print('pre-commit: BLOCKED - python is not installed (kitbag lint / flow cannot run)')
        return 1
    sec = [f for f in _git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '--', '*.py', '*.js', '*.mjs', '*.md')[1] if not _unstaged(root, f)]   # ref-ok: SEC_GEN types
    if sec:
        _kitbag('sections', '--fix', *[osp.join(root, f) for f in sec])
        for f in sec:
            if _unstaged(root, f):
                _git('add', '--', f)
                print(f'pre-commit: Sections: map of {f} regenerated and staged')
    for f in _git('diff', '--cached', '--name-only', '--diff-filter=ACMR', '--', '*.py')[1]:   # a broken hook script fails open
        r = proc.run_exe(proc.python_exe(), ['-m', 'py_compile', osp.join(root, f)])
        if r.code:
            print(f"pre-commit: BLOCKED - py_compile {f}: {' '.join(f'{r.out}{r.err}'.splitlines()[:4])}")
            return 1
    if _git('diff', '--cached', '--name-only', '--', 'agents/*', 'kitlib/crafty/kit.example.json')[1]:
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
    caps = 'kitlib/bossy/kitbag.py' in stb   # a commit that moves the caps owns every BUDGET it makes
    mains = [p for p in probs if p.get('code') == 'BUDGET' and not caps and _git1('rev-parse', f":{p.get('where')}") == _git1('rev-parse', f"origin/main:{p.get('where')}") != '']
    for p in mains:   # LRN15-P4: a file over its cap on origin/main as this commit leaves it is main's to trim, never every branch's block
        print(f"pre-commit: warning: BUDGET {p.get('where')} is over its cap on origin/main too (this commit leaves it as is): {p.get('problem')}")
    probs = [p for p in probs if p not in mains]
    if probs:
        print(f'pre-commit: BLOCKED - kit-lint: {len(probs)} problem(s):')
        util.emit([f"  {p.get('code')} {p.get('where')}: {p.get('problem')}" for p in probs[:25]])
        return 1
    return 0


# ---- health verb: the SessionStart hook; skips network except optional -Fetch (10-min cached)
def set_bash_python(env_file=None):
    """Ensure real python.exe precedes shims on Git Bash PATH via CLAUDE_ENV_FILE."""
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
    ex = util.kit_cmd('orch', ['setup', '-Exclude'], timeout=120).out.splitlines()   # param-ok: hang bound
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
        parts.append(f"pre-push gate off (run: python -X utf8 {osp.join(paths.KITLIB, 'bossy', 'bossy.py')} setup)")
    pf = paths.kit_path('kit-protect')
    rows = [x for x in (jsonio.read_text(pf) or '').splitlines() if x] if osp.exists(pf) else []
    bad = ['unchecked'] if not rows else [x for x in rows if not re.match(r'^\S+ (ok|set|skip)', x)]
    if bad:
        parts.append(f"origin main protection: {', '.join(bad)} (run: bossy.py setup)")
    return [f"kit: {'; '.join(parts)}"] if parts else []


STATUS_FIRST = ('paused/crashed', 'runs of other', 'heartbeat')   # lines the coordinator acts on at once (bossy E1, E3)


def pyc_line(dont_write, prefix):
    """One warning when python writes no shared bytecode (owner dec-turn-one): writes off, or a folder other than the runtime path pyc."""
    import _kit   # PYC: the main checkout's folder, the hooks' -X pycache_prefix (worktrees too)
    if dont_write or osp.normcase(osp.abspath(prefix or '')) != osp.normcase(osp.abspath(_kit.PYC)):
        return (f"python bytecode cache off or split (PYTHONDONTWRITEBYTECODE set, or the prefix is not {_kit.PYC}): kit hooks "
                'start about 2x slower; unset the first, unset or fix PYTHONPYCACHEPREFIX (SETUP.md "Wiring")')
    return ''


def fit_status(msgs, room):
    """health's status text within <room> chars: whole messages only (never a cut command or cron prompt), action lines first."""
    msgs = [str(m) for m in msgs]
    if not msgs:
        return ''
    text = ' | '.join(msgs) + ' (bossy Events)'
    if len(text) <= room:
        return text
    keep, used = [], 60
    for m in sorted(msgs, key=lambda m: not m.startswith(STATUS_FIRST)):
        if used + len(m) + 3 <= room:
            keep.append(m)
            used += len(m) + 3
    return ' | '.join(keep) + f' (bossy Events; {len(msgs) - len(keep)} more: bossy.py health)'


def health(*, flow=False, fetch=False, checks=False):
    """Run SessionStart health checks and return hook JSON (-Checks runs background lint/tools; -Flow/-Fetch updates graph/origin)."""
    from bossy.lib import hooks
    kit = paths.KIT_DIR
    py = proc.python_exe()
    with_py = bool(py and (osp.isabs(py) or proc.which(py)))
    set_bash_python()
    try:   # SessionStart (startup, resume, compact): the context holds no earlier beat, the next supervise -Brief prints whole
        from bossy.lib import supervise
        supervise.forget_brief()
    except Exception as e:   # noqa: BLE001 (said, never a failed start)
        print(f'health: forget brief: {e}', file=sys.stderr)
    if checks:   # 6-7 s: background, health shows the last run
        if with_py:
            print(' '.join(_kitbag('lint', kit, '--summary', '--warn', '--no-flow').out.splitlines()))
            util.emit(_kitbag('tools', '--deploy').out.splitlines())
        return 0
    if flow or fetch:
        if fetch and osp.exists(osp.join(kit, '.git')):
            fh = osp.join(kit, '.git', 'FETCH_HEAD')   # one fetch per kitTests.fetchEveryMinutes across sessions
            if not osp.exists(fh) or (util.now().timestamp() - osp.getmtime(fh)) / 60 >= util.fparam('kitTests.fetchEveryMinutes'):
                _git('fetch', '--quiet', root=kit, timeout=120)   # param-ok: hang bound
                od = config.org_dir(kit)
                if od and osp.exists(osp.join(od, '.git')):   # the org layer's behind count (health)
                    proc.run_exe('git', ['-C', od, 'fetch', '--quiet'], timeout=120, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})   # param-ok: hang bound
            try:
                from _kit import params
                params.wake_due()   # reboot or wake: re-evaluate learned params
            except Exception as e:
                print(f'health: wake check: {e}', file=sys.stderr)
        return 0
    hook = None
    if sys.stdin is not None and not sys.stdin.isatty():   # workflows die with their session
        box = []
        reader = threading.Thread(target=lambda: box.append(sys.stdin.read()), daemon=True)   # a pipe nobody closes: 2 s, not a hang
        reader.start()
        reader.join(_HOOK_STDIN_SEC)
        try:
            hook = json.loads((box[0] if box else '') or 'null')
        except ValueError:
            hook = None
    hooks.run('register_session', hook=hook)
    try:   # notes: the harness view (rules/notes/); a compaction drops the shown notes: they inject again
        from _kit import notes
        notes.view(kit)
        if isinstance(hook, dict) and hook.get('source') == 'compact' and hook.get('session_id'):
            notes.reset_seen(f"{hook['session_id']}-{hook.get('agent_id') or 'main'}")
    except Exception as e:
        print(f'health: notes: {e}', file=sys.stderr)
    at = str(hook.get('agent_type') or '') if isinstance(hook, dict) else ''
    if at and osp.isfile(osp.join(kit, 'agents', f'{at}.md')):   # a kit crew agent run with --agent (local or headless): crew Start loads its notes; after a
        # compaction its roles' rules; router, status and upkeep are the coordinator's (a custom main-thread agent keeps them)
        from _kit import notes, status
        util.emit(status.session_start_text('', hook, notes.start_context('', notes.agent_roles(at)) if hook.get('source') == 'compact' else ''))
        return 0
    msgs = _health_kit_lines(kit)
    stopped = []
    if not isinstance(hook, dict) or hook.get('source') != 'compact':
        from bossy.lib import board, launch
        crashed = board.set_crashed()   # crash or power loss: a gone process -> crashed
        closed = hooks.run('close_finished_runs')   # finished, never closed: off the list
        if closed:
            msgs.append(f'closed {len(closed)} finished run record(s) nobody closed')
        for s in [s for s in launch.stopped_runs(hours=24) if not s.get('paused')]:   # param-ok: resume -All's 24 h window
            for x in [f for f in (s.get('file'), s.get('selfFile')) if f]:
                try:
                    util.update_entry(x, lambda j: None if j.get('crashed') else {**j, 'crashed': paths.kit_stamp()})
                except Exception:
                    pass
        listed = launch.list_lines(hours=24, brief=True)   # resume -All's window; param-ok: 24 h
        owned = [x for x in listed if x.startswith('owned by ')]
        stopped = [x for x in listed if not x.startswith('owned by ')]
        if owned:
            msgs.append(f"runs of other live sessions: {len(owned)} ({'; '.join(owned)}): no resume or recover here")
        if stopped:
            orch = osp.join(paths.KITLIB, 'bossy', 'bossy.py')
            cr = f'; {len(crashed)} board agent(s) marked crashed' if crashed else ''
            msgs.append(f"paused/crashed runs: {len(stopped)} ({'; '.join(stopped)}){cr}. Do: python -X utf8 '{orch}' resume -All (bossy E3); "
                        'finished ones: bossy.py launch -Done -RunId <id>.')
    if with_py:
        try:
            from crafty.lib import supervise_report
            msgs += list(supervise_report.background_call('health checks', osp.join(paths.KITLIB, 'bossy', 'bossy.py'), ['health', '-Checks']) or [])
        except Exception as e:
            print(f'health: background checks: {e}', file=sys.stderr)
    from bossy.lib import sessions
    od = list(sessions.beat_overdue() or [])
    msgs += od   # after a compaction too
    if not od and (stopped or [r for r in util.read_json_files(paths.kit_path('board')) if r.get('status') not in ('left', 'crashed')]):
        al = sessions.beat_arm_line()
        msgs.append(al if str(al).startswith('heartbeat held') else f'heartbeat: {al}')
    msgs += hooks.run('os_beat_health') + hooks.run('sessions_line') + [x for x in [pyc_line(sys.flags.dont_write_bytecode, sys.pycache_prefix)] if x]
    try:   # runOn spawn rule
        from crafty.lib import local_model
        roc =local_model.run_on_counts()
    except Exception:
        roc = None
    if roc and (roc.get('local') or roc.get('mode') == 'local'):
        msgs.append(f"local model: {roc.get('local')} unit(s) local, {roc.get('fallbacks')} fallback(s) 24 h: per spawn python -X utf8 "
                    f"'{osp.join(paths.KITLIB, 'crafty', 'crafty.py')}' local resolve -Unit <type>@<kind>; local -> its launch line (refused: cloud, say so)")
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
        from bossy.lib import outcomes
        due = outcomes.retro_due()
    except Exception:
        due = None
    if due:
        msgs.append(f'Kit learning: {due}. Run /learny to turn them into lessons and rule updates.')
    msgs += hooks.run('health_lines')   # weekly audit nudge, mirrors, org, orphans, ...
    rf = osp.join(kit, 'ROUTER.md')
    router = (jsonio.read_text(rf) or '').strip() if osp.exists(rf) else ''
    cap, floor = notes.HOOK_CAP, notes.STATUS_ROOM
    try:   # bound rules (the main session's; a subagent's after its compaction), then ROUTER.md with mode-only blocks rendered
        hk = hook if isinstance(hook, dict) else {}
        main_or_compact = not hk.get('agent_id') or hk.get('source') == 'compact'
        roles = notes.agent_roles(str(hk.get('agent_type') or '') if hk.get('agent_id') else '') if main_or_compact else []
        router = notes.start_context(router, roles)
    except Exception as e:
        print(f'health: start context: {e}', file=sys.stderr)
    text = fit_status(msgs, min(3000, max(floor, cap - 400 - len(router))))   # the whole context stays under the harness's hook cap
    from _kit import status
    util.emit(status.session_start_text(text, hook, router))
    return 0
