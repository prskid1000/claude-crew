"""kit-admin (port of lib/kit_admin.py minus learn, which is lib/learn.py, and land, which is lib/land_train.py): the kit's git hooks,
the land line's pre-push gate, health and setup lines (weekly audit, mirrors, org layer, browser policy), the weekly kit tests, the
state-lint supervise flag.
Usage: bossy.py prepush (stdin: git's pre-push lines) | precommit | health.
Exit codes: 0 ok · 1 blocked (prepush, precommit) · 2 usage.
Sections: L18-63 helpers · L66-83 health · L86-154 mirrors · L157-323 org layer · L326-415 browser policy · L418-701 impact gate ·
  L704-839 prepush · L842-879 land · L882-995 weekly tests · L998-1026 state lint · L1029-1113 precommit ·
  L1116-1386 health verb · L1389-1408 moved"""
import ast, contextlib, datetime, functools, glob, importlib, json, os, re, shutil, subprocess, sys, threading, time
import os.path as osp

from _kit import clock, config, decisions, jsonio, net, notes, os_, paths, proc, stops
from bossy.lib import util

LAND = 'kit-land'


# ---- helpers: git, python, the main clone, the crew
crew_rx = config.crew_rx   # decide, scope, practice_capture, devtools_render read it here


def _root():
    return paths.KIT_DIR


def _git(*a, root=None, timeout=60):
    """git -C <root> ...: (code, stdout lines)."""
    r = proc.git(root or _root(), *a, timeout=timeout)
    return r.code, [x for x in str(r.out or '').splitlines() if x.strip()]


class GitUnread(Exception):
    """git did not answer a question of the push gate: what it would have named is unknown."""


def _git_read(*a, root=None, ok=(0,)):
    """_git's lines; an exit not in ok (a failed or hung git) raises GitUnread, never an empty answer."""
    c, o = _git(*a, root=root)
    if c not in ok:
        raise GitUnread(f"git {next((x for x in a if not x.startswith(('-', 'core.'))), '')} exit {c}")
    return o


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
        from bossy.lib import crash_gate
        return f"Kit audit due (last {last.astimezone().strftime('%Y-%m-%d') if last else 'never'}, every {util._num(every)} days): {crash_gate.ask_first() or 'spawn one kitty agent (bossy E13).'}"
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


def _no_prompt_env():
    """A git child's env: stored credentials or a refusal, never a login prompt (per call: this process's env stays)."""
    return {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}


def sync_mirrors(kit=None):
    """A behind / never-seen mirror gets origin/main, fast-forward only; a refusal fetches its main; one try per sync.everyMinutes."""
    kit, lines = kit or _root(), []
    sf = osp.join(paths.kit_path('cache', create=True), 'kit-mirror-fail.txt')
    if osp.exists(sf) and (util.now().timestamp() - osp.getmtime(sf)) / 60 < util.fparam('sync.everyMinutes'):
        return lines
    for ms in [m for m in mirror_state(kit) if m['state'] in ('behind', 'unknown')]:
        r = stops.push(kit, ms['remote'], 'refs/remotes/origin/main:refs/heads/main', timeout=120, env=_no_prompt_env(), run='kit-mirror')   # param-ok: hang bound; what is on main already
        if r.code:
            proc.run_exe('git', ['-C', kit, 'fetch', '-q', ms['remote'], 'main'], timeout=120, env=_no_prompt_env())   # param-ok: hang bound
            with open(sf, 'w', encoding='utf-8') as fh:
                fh.write(paths.kit_stamp())
            last = [x for x in f'{r.out}\n{r.err}'.splitlines() if x.strip()]
            lines.append(f"FAILED {ms['remote']}: {last[-1] if last else ''}")
        else:
            if osp.exists(sf):
                os.remove(sf)
            lines.append(f"pushed {ms['remote']}: origin/main{f' (+{ms['behind']} commit(s))' if ms['behind'] else ''}")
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
    return net.net_exe('git', args, bucket, env=_no_prompt_env())   # an unknown repo must fail, never prompt for a login


def resolve_org_repo():
    """org.repo: its URL; none = no org layer; unset = the first kit remote whose <url>-org answers."""
    s = str(config.setting('org.repo', '') or '')
    if s:
        return '' if s == 'none' else s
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
            out.append(f'skill {n}: linked from the org layer' if osp.exists(lnk) else f'skill {n}: NOT linked from the org layer (the link {lnk} could not be made)')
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
    """KIT_IMPACT_OK=<decision id> counts only when that decision is answered with a plain yes by a person (not a crew agent)."""
    from bossy.lib.decide import plain_yes
    dk = jsonio.read_json(osp.join(main_path('decisions'), f'{ok}.json')) if re.fullmatch(r'[\w.-]+', ok or '') else None
    return isinstance(dk, dict) and dk.get('status') == 'answered' and plain_yes(dk.get('answer'), dk.get('options')) and not re.match(crew_rx(), str(dk.get('by') or '')) and not decisions.no_word(dk, paths.main_clone())


def impact_gate(stage, blobs, tree='', sha=''):
    """Evaluate pre-commit/pre-push impact and coverage gates on kit/* branches; returns list of block reasons."""
    root = _root()
    br = ''.join(_git_read('rev-parse', '--abbrev-ref', 'HEAD')[:1]).strip() if sha else _git1('rev-parse', '--abbrev-ref', 'HEAD')   # a push: a failed git blocks (GitUnread)
    if sha and _git('merge-base', '--is-ancestor', sha, 'refs/remotes/origin/main')[0] == 0:   # already on origin/main: a mirror push
        return []
    if sha and not br.startswith('kit/'):   # a push of a kit branch from elsewhere
        br = ''.join(_git_read('for-each-ref', '--points-at', sha, '--format=%(refname:short)', 'refs/heads/kit/*')[:1]).strip()
    if not blobs or stage != 'push' and not br.startswith('kit/'):   # a push to main is gated whatever the branch is called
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
            return hits + [f'IMPACT      KIT_IMPACT_OK={ok} names no owner decision answered yes (bossy.py decide ask, the owner answers)']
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


def reusable_areas(root, areas, tree, br, src=None):
    """kit_tests.py reuse: the areas green on this tree or a tree no change of theirs touches (_red_areas strict:
    a train reuse row never counts). src: a dict filled with {area: the record it is green from}."""
    rc = (branch_receipts(br) or [{}])[-1]
    f_area = {f: [x for x in (v or rc.get('areas') or []) if x] for f, v in (rc.get('fileAreas') or {}).items()}   # receipt_cover's map: a no-area file touches every area, as the push gate sees it
    mb = _git1('merge-base', 'HEAD', 'origin/main', root=root)
    for f, v in (receipt_cover(br, push_blobs(mb, 'HEAD', root=root))[2] if mb else {}).items():   # the gate's per-blob map: an older receipt can widen a file
        if v:   # an empty map leaves the file to the strict pick
            f_area[f] = sorted(set(f_area.get(f, [])) | set(v))
    red = _red_areas(root, areas, f_area, tree, strict=True, src=src)
    return [a for a in areas if a not in red]


@functools.lru_cache(maxsize=4096)
def _load_rx(f):
    """How a test loads python file f: a top-level import, its dotted name (kitfn('crafty.lib.gate')), from <pkg> import it, plugin('<x>') for kitbag_<x>.py."""
    pkg, _, mod = f[:-3].replace('/', '.').rpartition('.')
    p, m = re.escape(pkg.removeprefix('kitlib.')), re.escape(mod)
    rx = [rf'^\s*(?:from|import)\s+{m}\b(?!\.)']
    if pkg.startswith('kitlib.'):   # a skill's own script has no package
        rx += [rf'(?<![\w.]){p}\.{m}\b', rf'\bfrom {p} import (?:\([^)]*|[^\n]*)\b{m}\b']
    if f.startswith('kitlib/bossy/kitbag_'):
        rx.append(rf"""plugin\(['"]{re.escape(mod[7:])}['"]\)""")
    return re.compile('(?m)' + '|'.join(rx))


def loads_module(f, text):
    """Whether a test's text loads code file f: one rule for the pick (kitbag_impact.own_areas) and the reuse key."""
    return f.endswith('.py') and not f.startswith('kitlib/tests/') and _load_rx(f).search(text) is not None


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


@functools.lru_cache(maxsize=1)
def _change_pick(root, tree):
    """pick(f, t): the areas the blast-radius pick (kitbag_impact pick_areas) maps for f's change from tree or commit t to root's files (at tree)
    plus every other area the change can reach (reach_areas: a pick is cut to a hub's few areas, a reuse is not). []: no area knows it; None: it
    touches every area (shared code or config, the pick failed, or the file is deleted and no doc or area test). One model per tree, one pick per old blob."""
    model, blobs, seen = {}, {}, {}

    def pick(f, t):
        if t not in blobs:
            rows = _git('-c', 'core.quotepath=off', 'ls-tree', '-r', t, root=root)[1]
            blobs[t] = _blob_rows(rows)
        key = f, blobs[t].get(f, '')
        if key not in seen:
            try:
                if not model:
                    bd = osp.join(paths.KITLIB, 'bossy')
                    if bd not in sys.path:
                        sys.path.append(bd)
                    import kitbag
                    fl, k = kitbag.plugin('impact'), kitbag.load(root)
                    model.update(fl=fl, data=fl.page_data(k, []), texts={x: k.texts.get(x, '') for x in k.files})
                fl, data, texts = (model[x] for x in ('fl', 'data', 'texts'))
                got, more = fl.pick_areas(root, data, texts, f, t, stable=set())[0], fl.reach_areas(root, data, texts, f, t)   # a stable-tier area the branch needs is no reason to skip it
                if not osp.exists(osp.join(root, f)) and not fl.is_doc(f) and not fl.AREA_RX.match(f):   # its graph is gone: who used it is unknown
                    got = None
                else:
                    got = None if more is None else sorted({*got, *more})
                seen[key] = got
            except Exception:
                seen[key] = None
        return seen[key]
    return pick


def main_touched(root, sha, areas):
    """The areas that main's changes since sha's merge-base touch: sha's own green run never saw them together (train_reuse runs them)."""
    main = _git1('rev-parse', 'origin/main', root=root)
    base = _git1('merge-base', sha, main, root=root) if sha and main else ''
    if not base:
        return set(areas)
    if base == main:
        return set()
    new, off = (_git('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', x, main, root=root) for x in (base, sha))
    if new[0] or off[0]:
        return set(areas)
    files = [f for f in sorted(set(new[1]) & set(off[1])) if not _same_code(root, base, main, f)]   # a file sha already holds as main has it (its landed producer's) was in its run
    tree = _git1('rev-parse', 'HEAD^{tree}', root=root)
    return set(_red_areas(root, list(areas), {}, tree, recs=[{'tree': base, 'areas': dict.fromkeys(areas, 'pass')}], diff=lambda *_: (0, files), pick=_change_pick(root, tree)))   # the gate's own rule


def head_passes(sha, branch, recs=None):
    """{area: at} the author ran green at commit sha: each area's newest real run on a clean checkout of it (receipt 'sha') passed."""
    last = {}
    for r in (area_recs() if recs is None else recs) if sha else []:
        if r.get('sha') == sha and r.get('clean') and r.get('branch') == branch and isinstance(r.get('areas'), dict):
            last.update({a: (v, r.get('at')) for a, v in r['areas'].items() if a not in (r.get('reused') or [])})
    return {a: at for a, (v, at) in last.items() if v == 'pass'}


@functools.lru_cache(maxsize=128)
def _tree_blobs(root, t):
    """{path from the repo top, as git diff names it: blob sha} of tree or commit sha t. A sha names one content, so one read serves the
    process; a failed read raises (never kept)."""
    code, rows = _git('-c', 'core.quotepath=off', 'ls-tree', '-r', '--full-tree', t, root=root)
    if code:
        raise OSError(f'git ls-tree {t}')
    return _blob_rows(rows)


@functools.lru_cache(maxsize=4096)
def _blob_code(root, blob):
    """The hash of a python blob's ast dump, its Sections: map numbers blinded (comments never reach the ast; docstrings stay:
    scripts print __doc__); None: no parse. An area pick asks for the same few blobs from hundreds of old trees."""
    r = proc.git(root, 'cat-file', '-p', blob)
    if r.code:
        raise OSError(f'git cat-file {blob}')
    try:
        return paths.hash_text(ast.dump(ast.parse(_map_blind(r.out))), 'SHA1')
    except (SyntaxError, ValueError):
        return None


def _same_code(root, t1, t2, f):
    """Whether f differs between the two trees in comments only (LAND-COMMENT: the green run still holds)."""
    if not f.endswith('.py') or not all(re.fullmatch(r'[0-9a-f]{40}', x) for x in (t1, t2)):
        return False
    try:
        a, b = (_blob_code(root, _tree_blobs(root, t)[f]) for t in (t1, t2))
    except (KeyError, OSError):   # added, deleted or renamed; or git failed
        return False
    return a is not None and a == b


def _red_areas(root, need, f_area, tree, recs=None, diff=None, strict=False, pick=None, src=None):
    """Areas without a green kit-tests record of this tree, or of another tree whose differing files none of them touch.
    recs / diff(tree_a, tree_b) -> (code, files): the area records and the tree diff (touches and tests pass their own: no pick then).
    f_area maps the branch's own change only; what main or a rebase brought is mapped by pick(file, old tree) -> [area] | None (None:
    unknown, it touches every area; _change_pick), else an area main changed under the branch lands untested (GATE-MAIN-ONLY-AREA).
    strict: a train reuse row never counts; without a pick a kit file the receipt never mapped touches every area. src: filled with {green area: its record}.
    A code change to kitlib/tests/<file> (setup every run loads: conftest, helpers, mysqld, contracts, pytest.ini) or to the area's
    test file in any marker folder (deleted too) touches it."""
    recs = area_recs() if recs is None else recs
    pick = pick or (None if diff else _change_pick(root, tree))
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
        return loads_module(f, a_txt[a])

    def brought_hit(t, a, f):
        """Whether f's change since t touches a beyond f_area: by the pick, also for a mapped file (main can change its other functions)."""
        if pick is None:
            return strict and f.startswith('kitlib/') and f not in f_area
        got = pick(f, t)
        return got is None or a in got

    code_seen = {}

    def code_changed(t, f):
        if (t, f) not in code_seen:
            code_seen[t, f] = not _same_code(root, t, tree, f)
        return code_seen[t, f]

    def on_tree(r, a):
        t, new = str(r.get('tree') or ''), tuple(r.get('untracked') or ()) if r['areas'].get(a) == 'pass' else ()   # new: in the tree, but not in the kit copies its tests ran on (voids a pass only)
        if t == tree and not new:
            return True
        if (t, a, new) not in tree_seen:
            if t not in diffs:
                c, o = diff(t, tree) if t != tree else (0, [])
                diffs[t] = ['?'] if c else o
            near = lambda f: re.fullmatch(rf"kitlib/tests/([^/]+|[^/]+/test_{a.replace('-', '_')}\.py)", f) or a in f_area.get(f, []) or named(a, f)
            changed, files = (lambda f: f in new or code_changed(t, f)), dict.fromkeys([*diffs[t], *new])
            tree_seen[t, a, new] = not (any(f == '?' or near(f) and changed(f) for f in files)   # every cheap look first: a pick loads the whole model
                                        or any(brought_hit(t, a, f) and changed(f) for f in files))
        return tree_seen[t, a, new]
    red = []
    for a in need:   # the newest real run on a matching tree decides (newest first: 500 records x every diff file hung land board)
        last = next((r for r in reversed(recs) if isinstance(r.get('areas'), dict) and a not in (r.get('reused') or []) and (a in r['areas'] and on_tree(r, a)
                     or not strict and a in (r.get('fromAreas') or {}) and str(r.get('tree')) == tree)), None)   # a train reuse: the push gate, its exact tree only
        if not last or {**(last.get('fromAreas') or {}), **last['areas']}.get(a) != 'pass':
            red.append(a)
        elif src is not None:
            src[a] = last
    return red


# ---- prepush: local files, org paths, org terms, impact gate (the kit's .githooks/pre-push)
def push_blobs(base, head, root=None, read=None):
    """{path: blob sha ('' = deleted)} of the files head changes over base: the impact gate's input (prepush, the land train). read: _git_read stops on a failed git."""
    read = read or (lambda *a, root=None: _git(*a, root=root)[1])
    pf = read('-c', 'core.quotepath=off', 'diff', '--name-only', '--no-renames', base, head, root=root) if base else []
    return {f: '' for f in pf} | _blobs(head, pf, root, read)


def _blob_rows(rows):
    """{path: blob sha} of git ls-tree lines."""
    return {m.group(2): m.group(1) for ln in rows if (m := re.match(r'^\S+ blob (\w+)\t(.+)$', ln))}


def _blobs(rev, files, root=None, read=None):
    """{path: blob sha} of files at rev (git ls-tree); none listed: {}."""
    read = read or (lambda *a, root=None: _git(*a, root=root)[1])
    rows = read('-c', 'core.quotepath=off', 'ls-tree', '-r', rev, '--', *files, root=root) if files else []
    return _blob_rows(rows)


def push_revs(ups, remote, root=None):
    """The commits a push publishes: each pushed sha over <remote>/main (else origin/main) and its old remote sha, never `--not --remotes`
    (2026-12-09: stale remote-tracking refs of a rewritten history hid org-term commits from the scan). A failed git: GitUnread; nothing pushed: no question."""
    if not ups:
        return []
    main = next((m for m in (f'refs/remotes/{remote}/main', 'refs/remotes/origin/main') if _git_read('rev-parse', '-q', '--verify', m, root=root, ok=(0, 1))), '')
    out = []
    for u in ups:
        rs = u.get('rsha') or ''
        old = [rs] if rs.strip('0') and _git1('cat-file', '-t', rs, root=root) == 'commit' else []   # git's rsha is the live remote value
        out += _git_read('rev-list', u['lsha'], '--not', *([main] if main else ['--remotes']), *old, root=root)
    return list(dict.fromkeys(out))


def commit_secrets(revs, root=None):
    """The pre-push 'SECRET' lines: a key on an added line or in the message of any of these commits (precheck's key forms, and gitleaks where it is
    installed: that one skips lock files, merges and what an allow comment names): file and line, never the value. A scan that did not run is a line too."""
    from crafty.adapters import precheck
    root, out = root or _root(), []
    key_form = lambda t: next((k for k, rx in precheck.SECRET_RX if k != 'secret literal' and rx.search(t)), '')   # that one guesses by the name beside it
    for i in range(0, len(revs), 500):   # Windows caps a command line at 32,767 characters
        part = revs[i:i + 500]
        hits, err = precheck.gitleaks(root, ' '.join(['--no-walk', *part]))
        r = proc.git(root, '-c', 'core.quotepath=off', 'show', '--format=', '--unified=0', '--no-color', '--no-ext-diff', '--no-textconv', '--text',
                     '--src-prefix=a/', '--dst-prefix=b/', '--remerge-diff', *part)
        said = proc.git(root, 'show', '-s', '--format=%x00%H%n%B', *part)
        err = err or next((f'git show exit {x.code}' for x in (r, said) if x.code), '')
        if err:
            return [f'SECRET SCAN the pushed commits were not scanned: {err}']
        found = {(f, n): k for f, n, k in hits or []}
        for f, n, t in precheck.added_lines(r.out):
            if k := key_form(t):
                found.setdefault((f.rstrip('\t'), n), k)   # git ends a name with a blank in it with a tab
        out += [f'SECRET      {f}:{n} ({k}) in a pushed commit: take it out of that commit (git log --oneline -- {f}; amend or rebase) and replace '
                'the key. A made-up value: build it from parts' for (f, n), k in found.items()]
        out += [f'SECRET      the message of {m[:8]} holds a key ({k}): reword that commit and replace the key' for m in said.out.split('\0')[1:] if (k := key_form(m))]
    return out


def prepush(*_git_args):   # git passes <remote> <url>; the refs come on stdin
    """Git pre-push hook verifying branch protection, lint, and impact-gate test receipts; what git did not list blocks the push."""
    try:
        return _prepush(*_git_args)
    except GitUnread as x:
        print(f'pre-push: BLOCKED - the pushed commits or files could not be read ({x}), so the check is not complete: git fetch, then push again')
        return 1


def _prepush(*_git_args):
    root, zero, hits = _root(), '0' * 40, []
    raw = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    refs = [p for p in (ln.split() for ln in raw.splitlines() if ln.strip()) if len(p) >= 4]
    ups = [dict(lref=p[0], lsha=p[1], rref=p[2], rsha=p[3]) for p in refs if p[1] != zero]
    if any(p[1] == zero and p[2] == 'refs/heads/main' for p in refs):
        print('pre-push: BLOCKED - main is never deleted')
        return 1
    if refs and not ups:   # deletes only (wt remove's wip/<branch> after LANDED): no content to scan; an untracked file in the clone refused it (tidy-27)
        return 0
    revs = push_revs(ups, _git_args[0] if _git_args else 'origin')
    if revs:
        files = []
        for r in revs:
            files += [f for f in _git_read('diff-tree', '--no-commit-id', '--name-only', '--diff-filter=ACMR', '-r', r) if f not in files]
        if files:
            ign = []
            for i in range(0, len(files), 100):
                ign += _git_read('check-ignore', '--no-index', '--', *files[i:i + 100], ok=(0, 1))   # 1: none is ignored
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
        pbase = u['rsha'] if u['rsha'] != zero else ''.join(_git_read('merge-base', u['lsha'], 'origin/main', ok=(0, 1, 128))[:1])   # 1, 128: no common commit, no origin/main
        hits += impact_gate('push', push_blobs(pbase, u['lsha'], read=_git_read), _git1('rev-parse', f"{u['lsha']}^{{tree}}"), u['lsha'])
        if stops.stops():   # a push by hand (land take) brings no stopped branch either
            from bossy.lib import land_train
            try:
                me = (u['lref'] if u['lref'].startswith('refs/heads/') else _git1('symbolic-ref', '-q', 'HEAD') or '').replace('refs/heads/', '', 1)   # its own branch, also when it only picked its commits
                s = stops.stop_for(branch=sorted(land_train.carried(u['lsha'], (), root) | ({me} if me else set())))
                hits += [stops.refusal(s)] if s else []
            except land_train.TrainStop as x:
                hits.append(f'STOPPED     a stop is open and git did not say whose work this is: {x}')
    hits += commit_secrets(revs, root)
    terms = notes.push_terms()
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


def land_gate(branch):
    """Pre-push gate blocking branch push while another branch holds the front of the land line."""
    from _kit import gate
    line = _with_main(lambda: land_line(gate.lock_state()))
    hd = line[0] if line else None
    if hd and str(hd.get('branch') or '') != branch:
        return (f"LAND        {hd.get('holder')} ({hd.get('branch')}) is first in the kit landing queue since {util.hhmm(hd.get('at'))}: bossy.py land board -Agent <id> -Session <board session>"
                ' -Dir <worktree> puts you on the train (it tests and pushes)')
    return None


def _map_blind(text):
    """text with its Sections: map line numbers (first 40 lines, the map line and its wraps only) as L0: two maps then differ only
    where a section changed (LAND-SECT)."""
    lines, on = text.split('\n'), False
    for i, ln in enumerate(lines[:40]):
        on = re.search(r'Sections:\s*L\d', ln) is not None or (on and lines[i - 1].rstrip().endswith('·') and re.match(r'\s*(?:#|//)?\s*L\d+(?:-\d+)? ', ln) is not None)
        if on:
            lines[i] = re.sub(r'\bL\d+(?:-\d+)?(?= )', 'L0', ln)
    return '\n'.join(lines)


# ---- weekly tests: the full kit suite while nothing runs (supervise -AutoFix), else the essential set once per changed tree
def last_green(s):
    """The weekly run's greenAt; None = none."""
    return util.parse_at(str((s or {}).get('greenAt') or ''))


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
        moved = bool(tail) and any(x.startswith('TREE-MOVED') for x in log[log.index(tail):])   # the runner's own line, after its total
        reds = dict(s.get('reds') or {})
        from _kit import leases
        boot = leases.boot_time()
        st0 = util.parse_at(s.get('start'))
        if not tail and st0 and (queued or (boot and util.parse_at(boot) > st0)):   # cut by a restart or a full queue: due again at the next idle beat
            s['essAt' if ess else 'at'] = paths.kit_stamp('stored', st0 - datetime.timedelta(days=1))
            s['cut'] = 'queued' if queued else 'machine restart'
            if queued:
                out.append(f'kit tests ({kind}): skipped, queued behind another kit-tests run; due again at the next idle beat')
        elif moved:   # a landing updated the clone mid-run: no result, red or green; the new tree is due, the same one after retryHours
            if s.get('answers'):
                _answer_ask(fs, s)
                out.append(f'kit tests ({kind}): {tail} (TREE-MOVED: not counted); ask again: kit_tests.py --ask-full')
        elif tail.startswith('0 failure'):
            reds.pop('essential', None)
            if not ess:
                s['greenAt'], reds = s.get('start'), {}
            s['essTree'] = str(s.get('tree') or '')
            _answer_ask(fs, s)
        else:
            _answer_ask(fs, s)
            keep = osp.join(osp.dirname(lf), f'kit-tests-{kind}-red.txt')   # the next run starts a new log
            with contextlib.suppress(OSError):
                shutil.copyfile(lf, keep)
            reds = {**(reds if ess else {}), kind: f"kit tests ({kind}): {tail or 'no total (crashed)'}, {len([x for x in log if x.startswith('  [')])} failed check(s): {keep}{'' if ess else ' (fixed: run its red areas with kit_tests.py --area, then supervise -Ack hides this row for a day; only a green full run ends it: --ask-full starts a full run, only when the owner asks for it)'}"}
        s['reds'] = reds
        jsonio.write_atomic(sf, json.dumps(s, separators=(',', ':')))
    s = s if isinstance(s, dict) else {}
    tree = _git1('rev-parse', 'HEAD^{tree}')
    # at each beat until a green run of its set: said once, it was gone before anyone acted; back on the last green tree it is over
    out += [x for k, x in (s.get('reds') or {}).items() if k == 'full' or not tree or tree != s.get('essTree')]
    if not idle or (s and proc.pid_alive(s.get('pid'), s.get('start'))):
        return out
    asked = fs['asked']   # kit_tests.py --ask-full: an owner-asked full run at this idle beat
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
    cmd = [proc.python_exe(), '-X', 'utf8', kt, *(['--full', '--slow'] if kind == 'full' else ['--set', 'essential'])]
    env = dict(os.environ, KIT_PRIORITY='background', KIT_TESTS_WIDE='idle')   # 'idle': wide even when the heartbeat runs in an agent session
    st = dict(at=paths.kit_stamp() if kind == 'full' else str(s.get('at') or ''), read=False, greenAt=str(s.get('greenAt') or ''), set=kind, tree=tree,
              essTree=str(s.get('essTree') or ''), essAt=paths.kit_stamp(), answers=asked, reds=s.get('reds') or {})   # a full run's try counts for essential too; a cut asked run runs again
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
    return [dict(level='WATCH', what=f"state file {b.get('file')}: {b.get('problem')}", action='Readers still take it: add the key to state.md or fix the writer' if str(b.get('problem')).startswith('drift:')
                 else 'Readers skip it: fix or move it aside, then kitbag.py state lint')
            for b in rows if isinstance(b, dict) and b.get('level') == 'BAD']


# ---- precommit: section maps, agents' Character / tools lines, node --check, impact gate, lint (.githooks/pre-commit)
def _unstaged(root, path):
    """Return True if a path has unstaged working-tree edits so hooks never auto-stage user changes."""
    r = proc.run_exe('git', ['-C', root, 'status', '--porcelain', '--', path])
    return any(len(x) > 1 and x[1] != ' ' for x in str(r.out or '').splitlines())


def new_undefined(code, main):
    """pyflakes' undefined names of code that main's text of the file does not have already; [] without pyflakes."""
    try:
        from pyflakes import checker, messages
    except ImportError:
        return []

    def names(src):
        try:
            found = checker.Checker(ast.parse(src)).messages
        except SyntaxError:
            return set()
        return {m.message_args[0] for m in found if isinstance(m, messages.UndefinedName)}
    return sorted(names(code) - names(main))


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
        if names := new_undefined(*('\n'.join(_git('show', f'{rev}:{f}')[1]) for rev in ('', 'origin/main'))):
            part = re.search(r'(^|/)(devtools|kitbag|video)(_\w+)?\.py$', f)   # runs in its host's namespace: names the check cannot see
            print(f"pre-commit: {'warning:' if part else 'BLOCKED -'} undefined name in {f}: {', '.join(names)} (a lost import, or an except name read in a lambda: bind it first)")
            if not part:
                return 1
    mf = 'kitlib/crafty/kit.example.json'
    if _git('diff', '--cached', '--name-only', '--', 'agents/*', mf)[1] or not _unstaged(root, mf):   # a rebase over a manifest change leaves stale tools lines git does not show (the kittools filter); an unstaged manifest edit is not this commit's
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
    mine = [p for p in probs if str(p.get('code') or '').startswith('SET-') and re.match(r'(machine|user) layer ', str(p.get('where') or ''))]
    for p in mine:   # a person's own settings file is no commit content: settings check and health report it, it never blocks a kit commit
        print(f"pre-commit: warning: {p.get('code')} {p.get('where')}: {p.get('problem')}")
    probs = [p for p in probs if p not in mine]
    if probs:
        print(f'pre-commit: BLOCKED - kit-lint: {len(probs)} problem(s):')
        util.emit([f"  {p.get('code')} {p.get('where')}: {p.get('problem')}" for p in probs[:25]])
        return 1
    return 0


# ---- health verb: the SessionStart hook; skips network except optional -Fetch (10-min cached)
def mark_shells(env_file=None):
    """Every shell of this session, its agents' too, carries KIT_PRIVATE_READER=0 (CLAUDE_ENV_FILE; hooks never get it): a Claude Code session started
    from one, by whatever command, is no private_reader."""
    env_file, line = env_file or os.environ.get('CLAUDE_ENV_FILE'), 'export KIT_PRIVATE_READER=0'
    if env_file and line not in (jsonio.read_text(env_file) or '').splitlines():
        with open(env_file, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')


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
        parts.append(f'{len(st) - 1} uncommitted change(s) (commit + push; org-only paths: kit.local.json localOnly)')
    m = re.search(r'\.\.\.(\S+)', head)
    if m:
        b, a = re.search(r'behind (\d+)', head), re.search(r'ahead (\d+)', head)
        parts += [f'{b.group(1)} commit(s) behind {m.group(1)} (git -C {kit} pull --rebase once no agents run)'] if b else []
        parts += [f'{a.group(1)} commit(s) ahead of {m.group(1)} (push them)'] if a else []
    from bossy.lib import setup as setup_state
    if not setup_state.hooks_on(kit):
        parts.append(f"pre-push gate off (run: python -X utf8 {osp.join(paths.KITLIB, 'bossy', 'bossy.py')} setup)")
    bad = setup_state.protect_bad()
    if bad:
        parts.append(f"origin main protection: {', '.join(bad)} (run: bossy.py setup)")
    return [f"kit: {'; '.join(parts)}"] if parts else []


STATUS_FIRST = ('left out', 'owner asks', 'unfinished runs', 'runs of other', 'heartbeat')   # lines the coordinator acts on at once (bossy E1, E3)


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


# the hook's budget for the status parts, from health's start: settings.json kills it at 15 s and the rules went with it (12-26:
# 34 s on a busy machine). A part not done by then is named; the sweeps and a run by hand have no limit
_STATUS_SEC = 6


def _within(parts, until):
    """Run the (name, fn -> None | line | lines) parts in order in one thread until <until> (time.monotonic; None: no limit):
    (the lines so far, the names not done)."""
    got, left = [], [n for n, _ in parts]

    def work():
        for name, fn in parts:
            try:
                r = fn()
                got.extend([r] if isinstance(r, str) else r or [])
            except Exception as e:   # noqa: BLE001 (said, never a failed start)
                print(f'health: {name}: {type(e).__name__}: {e}', file=sys.stderr)
            left.pop(0)
    t = threading.Thread(target=work, daemon=True)   # past the limit it dies with the process
    t.start()
    t.join(None if until is None else max(0.0, until - time.monotonic()))
    return list(got), list(left)


def _capped(context, text, cap):
    """context cut at a line so that context + text fit the hook cap (over it only a 2 KB preview shows), the cut named."""
    over = len(context) + len(text) + 2 - cap
    if over <= 0:
        return context
    def note(n):
        return (f'\nLEFT OUT at the {cap}-character hook cap: the last {n} characters of the rules and ROUTER.md: '
                f"read {osp.join(paths.KIT_DIR, 'ROUTER.md')}; rules: kitbag.py note find --role bossy")
    keep = context[:max(0, len(context) - over - len(note(len(context))))].rsplit('\n', 1)[0]
    return keep + note(len(context) - len(keep))


def health(*, flow=False, fetch=False, checks=False):
    """Run SessionStart health checks and return hook JSON (-Checks runs background lint/tools; -Flow/-Fetch updates graph/origin)."""
    t0 = time.monotonic()
    from bossy.lib import hooks
    kit = paths.KIT_DIR
    py = proc.python_exe()
    with_py = bool(py and (osp.isabs(py) or proc.which(py)))
    mark_shells()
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
        if fetch:
            from bossy.lib import os_timer
            if done := os_timer.change_over():
                print(done)
        if fetch and osp.exists(osp.join(kit, '.git')):
            fh = osp.join(kit, '.git', 'FETCH_HEAD')   # one fetch per kitTests.fetchEveryMinutes across sessions
            if not osp.exists(fh) or (util.now().timestamp() - osp.getmtime(fh)) / 60 >= util.fparam('kitTests.fetchEveryMinutes'):
                _git('fetch', '--quiet', root=kit, timeout=120)   # param-ok: hang bound
                od = config.org_dir(kit)
                if od and osp.exists(osp.join(od, '.git')):   # the org layer's behind count (health)
                    proc.run_exe('git', ['-C', od, 'fetch', '--quiet'], timeout=120, env=_no_prompt_env())   # param-ok: hang bound
            try:
                from _kit import params
                params.wake_due()   # reboot or wake: re-evaluate learned params
            except Exception as e:
                print(f'health: wake check: {e}', file=sys.stderr)
        return 0
    hook, unread = None, False
    if sys.stdin is not None and not sys.stdin.isatty():   # workflows die with their session
        box = []
        reader = threading.Thread(target=lambda: box.append(sys.stdin.read()), daemon=True)   # a pipe nobody closes: 2 s, not a hang
        reader.start()
        reader.join(_HOOK_STDIN_SEC)
        unread = not box   # a busy machine: still a hook, the limit holds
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
    rf = osp.join(kit, 'ROUTER.md')   # first, from local files: the rules and the router never wait for a status part
    router = (jsonio.read_text(rf) or '').strip() if osp.exists(rf) else ''
    try:   # bound rules (the main session's; a subagent's after its compaction), then ROUTER.md with mode-only blocks rendered
        hk = hook if isinstance(hook, dict) else {}
        main_or_compact = not hk.get('agent_id') or hk.get('source') == 'compact'
        roles = notes.agent_roles(str(hk.get('agent_type') or '') if hk.get('agent_id') else '') if main_or_compact else []
        router = notes.start_context(router, roles)
    except Exception as e:
        print(f'health: start context: {e}', file=sys.stderr)
    stopped = []
    orch = osp.join(paths.KITLIB, 'bossy', 'bossy.py')

    def unfinished():
        if isinstance(hook, dict) and hook.get('source') == 'compact':
            return []
        from bossy.lib import board, crash, launch
        msgs = []
        crashed = board.set_crashed()   # crash or power loss: a gone process -> crashed
        closed = hooks.run('close_finished_runs')   # finished, never closed: off the list
        if closed:
            msgs.append(f'closed {len(closed)} finished run record(s) nobody closed')
        launch.mark_cut()
        listed = launch.list_lines(hours=168, brief=True)   # param-ok: start's window
        owned = [x for x in listed if x.startswith('owned by ')]
        stopped.extend(x for x in listed if not x.startswith('owned by '))
        if owned:
            msgs.append(f"runs of other live sessions: {len(owned)} ({'; '.join(owned)}): no start here")
        if stopped:
            cr = f'; {len(crashed)} board agent(s) marked crashed' if crashed else ''
            msgs.append(f"unfinished runs: {len(stopped)} ({'; '.join(stopped)}){cr}. Only the owner's word starts one: python -X utf8 '{orch}' start -List (bossy E3); "
                        'finished ones: bossy.py launch -Done -RunId <id>.')
        ask = crash.lines()
        stopped.extend(ask)
        return msgs + ask

    def asks():
        from bossy.lib import supervise
        pd = [d for d in supervise.pending_decisions() if d.get('kind') != 'envfix' and d.get('blocking') is not False and not d.get('units')]   # as -Ask
        if pd:
            return f"owner asks open: {len(pd)} ({', '.join(str(d.get('id')) for d in pd[:4])}): python -X utf8 '{orch}' decide list -Ask"

    def heartbeat():
        from bossy.lib import sessions
        od = [x for x in [sessions.beat_overdue()] if x]   # after a compaction too
        if not od and (stopped or [r for r in util.read_json_files(paths.kit_path('board')) if r.get('status') not in ('left', 'crashed')]):
            al = sessions.beat_arm_line()
            od.append(al if str(al).startswith('heartbeat held') else f'heartbeat: {al}')
        return od

    def background():
        if not with_py:
            return []
        from bossy.lib import supervise_report
        return supervise_report.background_call('health checks', orch, ['health', '-Checks'])

    def local_line():   # runOn spawn rule
        from crafty.lib import local_model
        roc = local_model.run_on_counts()
        if roc and (roc.get('local') or roc.get('mode') == 'local'):
            return (f"local model: {roc.get('local')} unit(s) local, {roc.get('fallbacks')} fallback(s) 24 h: per spawn python -X utf8 "
                    f"'{osp.join(paths.KITLIB, 'crafty', 'crafty.py')}' local resolve -Unit <type>@<kind>; local -> its launch line (refused: cloud, say so)")

    def repos():
        from _kit import host
        rs = host.repo_sweep()
        if not rs:
            return []

        def one(r):
            return (f"{r.get('repo')} {r.get('branches')} branches · {r.get('worktrees')} worktrees"
                    + (f" · {r.get('removable')} to clean" if r.get('removable') else '') + (f" · {r.get('kept')} kept" if r.get('kept') else ''))
        at = util.parse_at(rs.get('at'))
        return (f"repos ({at.astimezone().strftime('%m-%d %H:%M') if at else ''} sweep): {'; '.join(one(r) for r in rs.get('repos') or [])} "
                '(kept = unpushed, open or dirty: bossy.py cleanup -DryRun -Detail)')

    def retro():
        from bossy.lib import outcomes
        due = outcomes.retro_due()
        return f'Kit learning: {due}. Run /learny to turn them into lessons and rule updates.' if due else None

    # quick local reads first, git next: what the limit cuts is the slow end
    parts = [('owner asks', asks), ('unfinished runs', unfinished), ('heartbeat', heartbeat), ('background checks', background),
             ('sessions', lambda: hooks.run('os_beat_health') + hooks.run('sessions_line')),
             ('python cache', lambda: pyc_line(sys.flags.dont_write_bytecode, sys.pycache_prefix) or None),
             ('local model', local_line), ('repo sweep', repos), ('kit learning', retro)]
    checks_ = [(t.rpartition('health_lines_')[2].replace('_', ' '), t, fn) for t, fn in hooks.targets('health_lines')]   # audit nudge, mirrors, org, orphans, ...
    slow = ('mirror', 'org')   # git per call
    parts += [(n, fn) for n, _, fn in checks_ if n not in slow]
    parts += [('kit repo', lambda: _health_kit_lines(kit))] + [(n, fn) for n, _, fn in checks_ if n in slow]
    msgs, late = _within(parts, t0 + _STATUS_SEC if isinstance(hook, dict) or unread else None)
    if late:
        msgs.insert(0, f"left out (not done in {_STATUS_SEC} s): {', '.join(late)}: python -X utf8 '{orch}' health")
    cap, floor = notes.HOOK_CAP, notes.STATUS_ROOM
    text = fit_status(msgs, min(3000, max(floor, cap - 400 - len(router))))   # the whole context stays under the harness's hook cap
    router = _capped(router, text, cap)
    from _kit import status
    util.emit(status.session_start_text(text, hook, router))
    sys.stdout.flush()
    return 0


# ---- moved: the land verb and the land train in land_train.py; loaded on first use (no import cycle)
_MOVED = {
    'bossy.lib.land_train': (
        'CONDUCTOR_ENV', 'PUSH_BACKOFF_SEC', 'TRAIN_AGENT', 'TRAIN_BRANCH', 'TRANSIENT_PUSH', 'TrainStop', '_fix_maps',
        '_merge_maps', '_notify', '_phase', '_say', '_train_run', '_train_wt', 'board_session_refusal', 'conduct',
        'conduct_detached', 'drop_landed', 'ensure_conductor', 'gate_areas', 'gate_culprits', 'land', 'land_board',
        'land_busy', 'land_unboard', 'land_wait', 'land_wait_line', 'land_waiting', 'lander_red', 'next_train', 'on_main',
        'run_train', 'touches', 'train_areas', 'train_bisect', 'train_build', 'train_dir', 'train_file', 'train_impact_ok',
        'train_lines', 'train_order', 'train_push', 'train_record', 'train_reuse', 'train_squash', 'train_state',
        'train_test', 'update_land'
    ),
}


def __getattr__(name):
    """old `kit_admin.<name>` callers of the moved names keep working (the train tree's train_areas subprocess too)."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
