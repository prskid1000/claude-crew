"""deploy_merge: bossy.py deploy merge (lib/deploy_merge.py). Merges the main line into a deploy branch through a deploy MR (-Mr:
deploy/<env> pushed, reused per env; MR per deploy.mergeMethod, merged on green), or tags it (deploys[].tag, {n} = the deployed head's sha7;
-Push pushes the tag). A deploy branch itself is never pushed to. Owner 2026-11-24: no date or counter in a ref.
Fixes over the ps1: the MR title comes from the commit subject on every path (the resume path crashed on an unset template, 2026-12-04:
shop-web!7045 opened by hand), line 2 of the commit <= 100 chars (80a3a54e), -ProseOk passes through to wt commit.
Usage: from bossy.lib.deploy_merge import deploy_merge (deploys.py calls it). Exit codes: 0 done / nothing to do · 1 failed / UNRESOLVED / REFUSED · 2 usage.
-Mrs that target the deploy branch itself (a cherry-pick MR) are merged as they are: each commit must cherry-pick a source-line commit.
deploy pick (deploy_pick) makes that MR from main-line MRs (a critical env deploys one fix, never all of main), then merges it the same way.
Sections: L19-506 helpers · L509-806 merge · L809-936 mr · L939-1039 pick · L1042-1088 resume"""
import collections, glob, itertools, os.path as osp, re, time

from _kit import cli, config, host as khost, jsonio, log, markdown, paths, stops
from bossy.lib import util

# detailed_merge_status while the host still computes mergeability (GitLab, GitHub 'unknown', Azure 'queued' / 'notSet')
COMPUTING = ('unchecked', 'checking', 'preparing', 'approvals_syncing', 'ci_still_running', 'unknown', 'queued', 'notset')


# ---- helpers: pins, texts
def decision_pin(id_):
    """Verify deploy decision pin from decision record or answered log line; missing raises ValueError (fail closed)."""
    if not id_:
        return None
    f = osp.join(paths.kit_path('decisions'), f'{id_}.json')
    d = jsonio.read_json(f) if osp.exists(f) else None
    if d is None:
        rows = [r for r in log.read_log(['decisions-log'], log.ALL)
                if r.get('event') == 'answered' and r.get('id') == id_]
        d = rows[-1] if rows else None
    if not d:
        raise ValueError(f'decision {id_} not found: its pin cannot be checked')
    from crafty.lib import process_gates
    return process_gates.deploy_word_pin(d)


def pin_refusal(decision, mrs, sources=None, envs=()):
    """(the word's pin, why it does not allow these MRs: '' = it does); one text for run, merge, pick and schedule. sources: a pick MR -> its source MRs."""
    try:
        pin = decision_pin(decision) or {}
    except (ValueError, NotImplementedError) as e:
        return {}, str(e)
    from crafty.lib import process_gates
    out = [str(m) for m in mrs if m and pin and not all(process_gates.deploy_pin_covers(pin, str(s)) for s in (sources or {}).get(m) or [m])]
    if out:
        its = [x for x in [pin.get('commit'), *(pin.get('mrs') or []), *(f'not {x}' for x in pin.get('not') or [])] if x]
        return pin, f"word {decision} does not cover {', '.join(out)} (its pin: {', '.join(its)})"
    if pin.get('pinned') and not pin.get('commit') and not mrs:
        return pin, f"word {decision} is pinned to MRs ({', '.join(pin.get('mrs') or [])}); pass -Mrs <the refs it covers>"
    return pin, process_gates.deploy_mr_no(decision, [str(s) for m in mrs if m for s in (sources or {}).get(m) or [m]], envs)


def deploy_word(env, decision, agent='', use=False, repo='', started=False):
    """(decide check's WORD line, '') when a person's word covers <env> (no -Decision: the standing deploy.triggers auto word; a recorded no
    still wins), else ('', why not); one text for run, merge, pick and schedule (dec-kit-ask). repo: the row that starts; started: this command's
    first check passed, its yes may turn 12 h old while it waits."""
    from bossy.lib import deploy_supervise
    if env in config.split_list(config.setting('deploy.hold', []) or []):
        return '', f'{env} is held by config: deploy.hold'
    no = f"no person's deploy word for {env} (decide record -Gate deploy -Item {env}, then -Decision <id>)"
    if not decision and not deploy_supervise.auto_word(env):
        return '', no
    a = ['decide', 'check'] + (['-Id', decision] if decision else []) + ['-Gate', 'deploy', '-Item', env] + (['-Agent', agent] if agent else []) + (['-Repo', repo] if repo else []) + (['-MaxHours', '24'] if started else [])
    wd = ' '.join(util.kit_cmd('orch', a + (['-Use'] if use else [])).out.split())
    if re.search(rf'\| question: {deploy_supervise.CHANGE}$', wd):
        return '', f'{no}: {wd.split()[1]} is a yes to one env option, no deploy'
    return (wd, '') if wd.startswith('WORD ') else ('', f"{no}: {wd or 'decide check printed nothing'}")


def pin_word(env, decision, repo=''):
    """The word whose pin limits this deploy: -Decision, else the person's word the auto check picked ('yes but not !2'); '' = the auto word alone."""
    m = None if decision else re.match(r'WORD (\S+)', deploy_word(env, '', repo=repo)[0])
    return decision or ('' if not m or m[1] == 'config' else m[1])


def carries_left_out(decision, env, rc, repo, src, tb='', fetch='', picks=False):
    """'' when the code that would ship (src: a ref, or a call after the fetch) has none of the MRs a person left out of env (process_gates.deploy_left_out),
    whatever -Mrs names; else why not, each MR with its reason. tb: the deploy branch, what is on it already (a pick of it too) is no news; picks: src's
    own commits are cherry-picks (same patch counts).
    TWO tests, each only refuses. landed: a commit of it, or a pick that names it, is in the code and no revert names its sha. Then verdict: each commit of
    it was reverted by name, undoing it changes nothing in what ships, no commit since brought it back; anything else holds and says so. Never add a pass."""
    from crafty.lib import process_gates
    me = str(rc.get('name') or '').lower()
    left = list({str(x).split('!')[-1]: (r, x) for r, x in process_gates.deploy_left_out(decision, [env]) if process_gates.left_repo(x) in ('', me)}.values())   # an MR once, its newest answer
    if not left:
        return ''
    how = 'a newer yes that names it (decide ask -Gate deploy -Item <env> -Mrs <it>), or deploy a commit without it (deploy merge -Commit)'
    if not repo:
        return f"{left[0][0].get('id')} leaves out {left[0][1]} and {me or 'the repo'} has no checkout to check the code: {how}"
    ha = _host_ha(repo, rc)
    for b in dict.fromkeys(x for x in (fetch, tb) if x) or ['']:
        if not _ok(util.git('fetch', '-q', 'origin', *([b] if b else []), cwd=repo)):   # a stale clone lacks a new merge of it
            return f"{left[0][0].get('id')} leaves out {left[0][1]} and whether the code carries it is unknown (fetch origin {b} failed): run it again"
    head = _rev(repo, src() if callable(src) else src)

    blind = []   # a git call that failed (1 from merge-base, rev-parse, merge-tree: it says no): its empty answer is no 'not in it'

    def ask(*a):
        r = util.git(*a, cwd=repo)
        if r.code and not (r.code == 1 and a[0] in ('merge-base', 'rev-parse', 'merge-tree')):
            blind.append(a[0])
        return r

    def on(c, ref):
        return _ok(ask('merge-base', '--is-ancestor', c, ref))

    def said(text, ref):   # a commit of ref whose message says so
        return ask('log', '-1', '--format=%H', '-F', f'--grep={text}', ref).out.strip()

    def pid(c):
        return _pid0(repo, c) or blind.append('show') or ''

    def holds(b, c, tip):   # b..c put onto tip changes nothing: tip has it, under any sha
        t = ask('merge-tree', '--write-tree', '--no-messages', f'--merge-base={b}', tip, c)
        return _ok(t) and bool(t.out.strip()) and t.out.split()[0] == ask('rev-parse', f'{tip}^{{tree}}').out.strip()
    ships = head
    if tb and head:   # what the deploy branch will hold: head merged into it (a conflict: head itself)
        t = ask('merge-tree', '--write-tree', '--no-messages', f'origin/{tb}', head)
        ships = _ok(t) and t.out.strip() and ask('commit-tree', t.out.split()[0], '-p', f'origin/{tb}', '-p', head, '-m', 'what ships').out.strip() or head

    def gone(b, c, tip):   # taking b..c out of tip changes nothing: tip has none of it
        return holds(c, b, tip)

    def undone(c, g, n):   # the commit of head that takes c back: by its sha, its merge's, or this repo's MR
        at, mc = f'{c}..{head}', str(g.get('merge_commit_sha') or '')
        mine = '|'.join(re.escape(x) for x in {me, str(ha.get('repo') or '').split('/')[-1].lower()} if x)
        rv = said(f'This reverts commit {c}', at) or mc and said(f'This reverts commit {mc}', at) or \
            ask('log', '-1', '--format=%H', '-i', '-E', f'--grep=This reverts merge request (([^ ]*/)?({mine}))?!{n}([^0-9]|$)', at).out.strip()
        return '' if rv and said(f'This reverts commit {rv}', f'{rv}..{head}') else rv

    def touched(names):   # as pathspecs; a list too long for one command line: their folders, else the whole tree (more commits looked at, never fewer)
        names = [_unquoted(x) for x in names]
        return next((x for x in (names, sorted({osp.dirname(y) or '.' for y in names})) if sum(map(len, x)) + 3 * len(x) < 16000), ['.'])

    def stays(p, b, c, files):   # p of the deploy branch brought b..c: it is live unless that branch stood without it since and head touches its files
        br = f'origin/{tb}'
        return holds(b, c, br) or not ask('diff', '--name-only', br, ships, '--', *files).out.strip() or \
            not [y for y in [*ask('rev-list', '--first-parent', '--ancestry-path', f'{p}..{br}', '--', *files).out.split(),
                             *ask('rev-list', '--first-parent', '--ancestry-path', f'{p}..{br}').out.split()[-1:]] if gone(b, c, y)]   # the last: the merge that brought p may have dropped it

    def live(c):   # on the deploy branch, or a whole pick of it (its message or its patch says so) is, and nobody took it out there
        if not tb:
            return False
        br, files = f'origin/{tb}', touched(ask('diff', '--name-only', '--no-renames', f'{c}^', c).out.splitlines())
        if on(c, br):
            return stays(c, f'{c}^', c, files)
        p = said(f'(cherry picked from commit {c})', br)
        if not p and ask('cherry', br, c, f'{c}^').out.startswith('-'):
            p = next((y for y in ask('rev-list', '--no-merges', br, f'^{c}', '--', *files).out.split() if pid(y) == pid(c)), '')
        return bool(p) and holds(f'{c}^', c, p) and not said(f'This reverts commit {p}', f'{p}..{br}') and stays(p, f'{c}^', c, files)

    def span(cs, g):   # (before, after) the MR as a whole
        mc = str(g.get('merge_commit_sha') or '')
        if g.get('state') != 'merged' and not on(cs[-1], ships):   # still open: less what it merged in from the main line
            tip = str(g.get('sha') or cs[-1])
            return ask('merge-base', tip, ships).out.strip(), tip
        if not g.get('squash_commit_sha') and mc and len(ask('rev-list', '--parents', '-n', '1', mc).out.split()) > 2:
            return f'{mc}^1', mc
        if g.get('state') == 'merged' and not g.get('squash_commit_sha') and not _rev(repo, str((g.get('diff_refs') or {}).get('base_sha') or '-')):   # its commits landed as they are, the first one unknown
            return '', cs[-1]
        return f'{cs[0]}^', cs[-1]

    def verdict(cs, g, n):
        """'' = proven out, 'in' = the code has it, else why neither can be told."""
        cs = [c for c in cs if not live(c)]
        if not cs:
            return ''
        if [c for c in cs if said(f'(cherry picked from commit {c})', head)]:
            return 'in'
        b, c = span(cs, g)
        backs = [undone(x, g, n) for x in cs if on(x, head)]
        if not all(backs) or b and holds(b, c, ships) and not gone(b, c, ships):
            return 'in'
        if not b:
            return 'where it starts is unknown'
        raw = [x.split(None, 5) for x in ask('diff', '--raw', '--no-abbrev', '--no-renames', b, c).out.splitlines()]
        files, blobs = [x[5] for x in raw if len(x) > 5], {x[3] for x in raw if len(x) > 5 and x[3].strip('0')} - {x[2] for x in raw if len(x) > 5}
        if not files and not blind:   # nothing in it
            return ''
        since = [ships, f'^{b}', *(f'^{x}' for x in backs)]
        came = ask('rev-list', '--full-history', *since, '--', *touched(files)).out.split()
        if not backs and not came and not blobs & {x.split()[0] for x in ask('rev-list', '--objects', *since).out.splitlines() if x.strip()}:   # older than the MR, or beside it
            return ''
        if not (gone(b, c, ships) or all(gone(f'{x}^', x, ships) for x in cs)):
            return 'lines it changes were changed by other commits too'
        parts = {(b, c), *((f'{x}^', x) for x in cs)}
        if y := next((y for y in came if not (tb and on(y, f'origin/{tb}')) and [1 for q in parts if holds(*q, y) and not gone(*q, y)]), ''):
            return f'commit {y[:8]} has it, no revert names that one'
        if not backs and blobs & {x.split()[0] for x in ask('rev-list', '--objects', *since, *([f'^origin/{tb}'] if tb else [])).out.splitlines() if x.strip()}:
            return 'a file of it is in the history under another name or commit'
        return ''

    def inside(c):
        rv = said(f'This reverts commit {c}', f'{c}..{head}') if on(c, head) else ''
        return (on(c, head) and not (rv and not said(f'This reverts commit {rv}', f'{rv}..{head}'))) or bool(said(f'(cherry picked from commit {c})', head))
    new = ask('rev-list', '--no-merges', f'origin/{tb}..{head}').out.split() if picks and head else []
    body = '\n'.join(ask('log', '-1', '--format=%B', c).out for c in new)
    why, cut = [], list(blind)
    for r, x in left:
        blind[:] = cut
        n = str(x).split('!')[-1]
        try:
            g = khost.invoke('mr.get', {**ha, 'n': n}, no_memo=True) or {}
        except Exception:   # noqa: BLE001 (unreadable: it may be in)
            g = {}
        landed = (_pick_commits(repo, g) or [str((g.get('merge_commit_sha') if g.get('state') == 'merged' else '') or g.get('sha') or '')]) if g else []
        if not head or not [c for c in landed if c]:
            why.append(f"{r.get('id')} leaves out {x} and whether the code carries it is unknown ({'host unreadable' if head else 'no such commit'}): run it again")
            continue
        def have(c):   # in this clone, else asked of the host by its sha
            q = ('rev-parse', '-q', '--verify', f'{c}^{{commit}}')
            return ask(*q).out.strip() or (_ok(util.git('fetch', '-q', 'origin', c, cwd=repo)) and ask(*q).out.strip())
        here = [c for c in landed if have(c)]
        merged = g.get('state') == 'merged'
        landed_in = [c for c in here if inside(c) and not (tb and on(c, f'origin/{tb}'))] or [c for c in here if new and (c in body or pid(c) and pid(c) in [pid(y) for y in new])]
        v = 'in' if landed_in else verdict(here, g, n) if here else ''
        if v != 'in' and merged and len(here) < len(landed) and str(g.get('target_branch') or tb) not in ('', tb, fetch):   # one still open and nowhere here is not in head
            v = f"merged into {g.get('target_branch')}, its commit is not in this clone: fetch that branch, then run it again"
        elif not v and blind:
            v = f'git {blind[0]} failed: run it again'
        if v == 'in':
            why.append(f"{r.get('id')} (\"{str(r.get('answer'))[:60]}\", {r.get('item')}) leaves out {x}, and the code to deploy ({head[:8]}) carries it")
        elif v:
            why.append(f"{r.get('id')} leaves out {x} and whether the code carries it is unknown ({v})")
    return f"{'; '.join(why)}: {how}" if why else ''


def _late_no(c, src):
    """Why a start that passed its first check may not go on: a no, an exclusion or a withdraw given while it waited; asked again right before the write."""
    env, rn, tb = c['env_name'], str(c['rc'].get('name') or ''), c.get('to') or ''
    if why := deploy_word(env, c['decision'], c.get('agent') or '', repo=rn, started=True)[1]:
        return why
    word = pin_word(env, c['decision'], rn)
    return pin_refusal(word, c.get('mrs') or [], c.get('picks'), [env])[1] or carries_left_out(word, env, c['rc'], c['repo'], src, tb, picks=bool(c.get('heads')))


def _row(c, names=(), claim=False):
    """'' while the word may (still) deploy this row through these MRs / this tag, else why not (process_gates.deploy_row); a closed MR never went out."""
    from crafty.lib import process_gates

    def state(n):
        try:
            return (khost.invoke('mr.get', {**c['ha'], 'n': n}, no_memo=True) or {}).get('state')
        except Exception:   # noqa: BLE001 (unreadable: it may have gone out)
            return None
    return process_gates.deploy_row(c['decision'], str(c['rc'].get('name') or osp.basename(c['repo'])), c['env_name'], c['to'], names, claim, state)


def _unquoted(n):
    """A file name as git prints it ("\\305\\274.txt": core.quotepath) -> the name itself."""
    return n if n[:1] != '"' else n[1:-1].encode('latin-1', 'backslashreplace').decode('unicode_escape').encode('latin-1', 'replace').decode('utf-8', 'replace')


def stopped_inside(repo, name, head, live='', since=None):
    """'' or why this deploy waits: its head holds a merged MR of stopped work that is not live yet, or changes one of that MR's files (live: the commit there now; since: the last deploy's time).
    Files, never patches or messages: a pick, a squash or a revert hides a commit, but work that ships changes its files. What git or the host cannot show waits too."""
    from _kit.clock import parse
    if not (open_ := stops.stops()):
        return ''
    out = lambda *a: r.out.strip() if _ok(r := util.git(*a, cwd=repo)) else None
    blind = []   # a git call that failed: nothing below may read its empty answer as 'no such file'
    has = lambda sha, tip: (n := util.git('merge-base', '--is-ancestor', sha, tip, cwd=repo).code) == 0 or n != 1 and bool(blind.append(sha))   # 1: git says no
    look = lambda *a: t if (t := out(*a)) is not None else blind.append(a)
    files = lambda a, b: None if (t := look('diff', '--name-only', '--no-renames', '--ignore-submodules=none', a, b)) is None else set(t.splitlines())
    live = live if live and _rev(repo, live) else ''

    def there(base, c, tip):   # tip's files already hold what base..c changed (a pick, a squash deploy), not reverted since; a conflict or an old git says no
        t = out('merge-tree', '--write-tree', '--no-messages', f'--merge-base={base}', tip, c)
        return bool(t) and t.split()[0] == out('rev-parse', f'{tip}^{{tree}}')

    def undone(base, c, tip):   # the files of base..c whose change tip no longer holds: taking it back again changes nothing there (a conflict does)
        t = util.git('merge-tree', '--write-tree', '--no-messages', f'--merge-base={c}', tip, base, cwd=repo).out.split()
        own, back = files(base, c), files(tip, t[0]) if t else None
        r = util.git('merge-tree', '--write-tree', '--name-only', '--no-messages', f'--merge-base={base}', tip, c, cwd=repo).out.splitlines()   # its tree, then the files in conflict
        part = (files(tip, r[0]) or set()) - set(r[1:]) if r else set()   # some of its lines were taken back: putting them in again is clean and changes the file
        return (set() if own is None or back is None else own - back) | part

    def moved(own, *spans, back=False):   # own plus the names later commits gave its files (back: the names from before); by commit: two trees would pair any two files that look alike
        for a, b in spans:
            for x in (look('log', *([] if back else ['--reverse']), '--format=', '--name-status', '--find-renames', '--diff-filter=R', f'{a}..{b}') or '').splitlines():
                old, new = x.split('\t')[1:][::-1 if back else 1]
                own = own | {new} if old in own else own
        return own

    def steps(fs, *cmd):   # per commit (log) or once (diff): (line (spaces squeezed: a moved block is indented anew) -> how many more of it the files fs hold, all files together (a renamed one adds nothing); (line, 0 or 1, the line before or after it) the same), its edits as (lines out, lines in); None: git cannot say
        fs, parts = sorted(_unquoted(f) for f in fs), []
        for i in range(0, len(fs), 100):
            r = util.git('--literal-pathspecs', *cmd[:1], '-U1', '--text', '--no-color', '--no-ext-diff', '--no-textconv', '--no-renames', '--submodule=short', '--ignore-submodules=none',
                         *cmd[1:], '--', *fs[i:i + 100], cwd=repo)
            if not _ok(r):
                return None
            cut_ = ['', *re.split(r'(?m)^\x01(\w*)\n', r.out)]   # at a line's start: a file's own \x01 has a sign before it
            for sha, part in zip(cut_[::2], cut_[1::2]):
                n, edits, hunks, body = collections.Counter(), [], [], False
                for x in part.split('\n'):
                    body = x.startswith('@@') or body and not x.startswith('diff --git ')
                    if x.startswith('@@'):
                        hunks.append([])
                    elif body and x[:1] in ('+', '-', ' '):
                        hunks[-1].append((x[0], ' '.join(x[1:].split())))
                for h in hunks:
                    for sign, by in (('-', -1), ('+', 1)):
                        side = [('', None), *(x for x in h if x[0] in (sign, ' ')), ('', None)]
                        for (_, a), (s_, x), (_, b) in zip(side, side[1:], side[2:]):
                            if s_ == sign:
                                n.update({x: by, (x, 0, a): by, (x, 1, b): by})
                    for same, e in itertools.groupby(h, lambda x: x[0] == ' '):
                        if not same:
                            e = list(e)
                            edits.append([{x for s_, x in e if s_ == sign} for sign in '-+'])
                parts.append((n, edits, sha))
        return parts

    def net(a, b, fs, parts=None):
        parts, n = parts or steps(fs, 'diff', a, b), collections.Counter()
        for p, *_ in parts or []:
            n.update(p)
        return None if parts is None else n

    def again(base, c, tip):   # the head brings base..c back, in part or edited: a file it added, a line it put in that tip lacks, or one it took out that tip has
        fs, had = moved(files(base, c) or set(), (base, tip), (tip, head)), names(tip)
        new = {f for f in names(c) - names(base) - had if not moved({f}, (c, tip)) & had}   # not one that is live under a later name
        if new & names(head) or any(x.split('\t')[1] in new and x.split('\t')[2] not in had for x in (look('diff', '--name-status', '--find-renames', '--no-rename-empty', '--diff-filter=R', c, head) or '').splitlines()):
            return True   # that file, under its own or another name
        if not fs & (files(tip, head) or set()):
            return False
        void, each = out('hash-object', '-t', 'tree', '--stdin') or '', steps(fs, 'log', '-p', '--format=%x01', '--no-merges', f'{tip}..{head}')   # the empty tree (no input); each commit the head adds: a line that came back and was edited again shows only there
        every, after = steps(fs, 'log', '-p', '--format=%x01%H', '--no-merges', '--full-history', f'{tip}..{head}'), out('rev-list', '--ancestry-path', f'{c}..{head}')
        after = None if after is None else set(after.split())
        each = None if None in (each, every, after) else [*each, *(p for p in every if p[2] in after)]   # settled against by a merge: only after it landed (a stacked branch brings the MR's first commits along)
        lack, goes = steps(fs, 'diff', tip, c), steps(fs, 'diff', tip, head)
        made = steps(fs, 'diff', base, c)
        did, lacks, does, pre, left = net(base, c, fs, made), net(tip, c, fs, lack), net(tip, head, fs, goes), net(void, base, fs), net(void, c, fs)
        if None in (did, made, lack, goes, lacks, does, pre, left, each):
            return True
        own = {x for x, n in did.items() if n and isinstance(x, str)}
        if not own:   # it only moved lines
            return bool(undone(base, c, tip) & files(tip, head))
        word = {x for x in own if re.search(r'\w', x)}
        its = {x for x in word if not (pre if did[x] > 0 else left)[x]}   # lines only it brought, or took out for good; a brace or 'return null;' is anybody's, unless the change has nothing else
        gone = {x for x in its or word or own if did[x] * lacks[x] > 0}
        if any(did[x] * k[x] > 0 for x in gone for k in [does, *(n for n, *_ in each)]):
            return True
        fresh = lambda ys: {y for y in ys if did[y] >= 0 and re.search(r'\w', y)}
        undid = {x for _, edits, _ in lack for cut, put in edits if not fresh(cut) for x in gone & put if did[x] > 0}   # taken out live with nothing in its place: undone there, not edited
        if any(undid & cut and any(does[y] > 0 for y in fresh(put)) for _, edits, _ in each for cut, put in edits):
            return True   # undone live only, its line edited on the main line: the edit ships (undone on both: that puts in nothing new)
        bare = {x for _, edits, _ in made for cut, put in edits if not any(re.search(r'\w', y) for y in put) for x in cut}   # it took these out and put nothing there: gone with its neighbours is gone too
        went = {x for _, edits, _ in goes for cut, put in edits for x in cut - put if x in bare or fresh(put) or all(did[y] < 0 for y in cut)}   # not one that stays (indented anew) or goes with its whole block
        return any(n < 0 and not isinstance(x, str) and x[0] in went and re.search(r'\w', x[0]) and not left[x] and lacks[x] < 0 and does[x] < 0 for x, n in did.items())   # a line it took out that stands elsewhere too, told by its neighbour: it goes again at the same place
    names = lambda t: set((look('ls-tree', '-r', '--name-only', '--full-tree', t) or '').splitlines())
    tracked = (jsonio.read_tracking() or {}).get('tasks') or {}
    for s in open_:
        ids = stops.both_ids([*(s.get('tasks') or []), s.get('name') if s.get('scope') == 'task' else ''])
        for ref in dict.fromkeys([*(s.get('mrs') or []), *(r for t, x in tracked.items() if str(t).lower() in ids for r in (x or {}).get('mrs') or [])]):   # and those tracked since the stop
            r, _, n = khost.norm_ref(ref).rpartition('!')
            if r.split('/')[-1].lower() != str(name or osp.basename(str(repo or ''))).lower():
                continue
            try:
                g = khost.invoke('mr.get', {'repo': khost.host_project(r, raw=True), 'n': n}, no_memo=True) or {}
            except Exception:   # noqa: BLE001 (unreadable: it counts)
                g = {}
            if g.get('state') in ('opened', 'closed'):
                continue
            mc, sq, at = str(g.get('merge_commit_sha') or ''), str(g.get('squash_commit_sha') or ''), parse(g.get('merged_at')) if g.get('merged_at') else None
            sha = mc or sq or str(g.get('sha') or '')   # neither: a fast-forward, the MR's head is what landed
            was = '' if since and at and at >= since else live   # merged after the last deploy: not live, whatever its commits' dates say
            if not head and since and at and at < since:
                continue
            one = sha == sq or mc and mc != str(g.get('sha') or '') and len((out('rev-list', '--parents', '-n', '1', mc) or '').split()) > 2   # a squash or a merge commit: its first parent is the line it landed on
            base = f'{sha}^1' if sha and one else str((g.get('diff_refs') or {}).get('base_sha') or '') or (f"{mc}~{g['commits']}" if mc and g.get('commits') else '')   # a rebase merge: as many commits as the MR had
            blind.clear()
            if (was and base and there(base, sha, was) or sha and was and has(sha, was) and not (head and base and (there(base, sha, head) and undone(base, sha, was) & (files(was, head) or set()) or again(base, sha, was)))) and not blind:
                continue   # live; in its history but undone in its files: reverted there, so a head that changes them back brings it back
            blind.clear()
            hit, inside = None, bool(sha and head and has(sha, head))   # None: unknown
            if head and base:
                low = was or out('merge-base', head, base)   # nothing known to be live: all since the head left the MR's line
                own, ships = files(base, sha), files(low, head) if low else None
                if own and ships:   # its files under any name: those its own line gave them later (a squash of it and a rename), and those from before (this branch still has the old one)
                    line = f"refs/remotes/origin/{g.get('target_branch') or '-'}"   # not here: that only finds fewer names
                    own = own | (moved(own, (sha, line)) if look('for-each-ref', '--format=%(refname)', line) else set()) | moved(own, (low, base), back=True)
                hit = None if own is None or ships is None else sorted(moved(own, (base, low), (low, head)) & ships)
                if hit == [] and not (inside and any(not moved({f}, (base, head)) & names(head) for f in own & names(sha) - names(head))) and not blind:   # in the head, but a file of it is there under no name git followed: it waits
                    continue
            why = 'its commit is in this deploy' if inside else f"it changes {', '.join(hit[:3])}{' ..' if len(hit) > 3 else ''}, as {ref} does" if hit else f'git or the host cannot show what {ref} landed: unknown'
            return stops.refusal(s, f'deploy of {name or repo}, which may bring {ref}, not live yet ({why})') + '; or a deploy pick of MRs that change none of its files'
    return ''


def subject(dep, from_, to, env):
    """The commit subject: the legacy commitTemplate ({from} {to} {env}) when set, else formats/merge-commit.json's subject."""
    ct = str(dep.get('commitTemplate') or config.setting('deploy.commitTemplate', '') or '')
    if ct:
        return ct.replace('{from}', from_).replace('{to}', to).replace('{env}', env), ct
    return f'chore(deploy): merge {from_} into {to}', ''


def commit_message(dep, from_, to, env, conflicts):
    """Build merge commit subject and body summarizing deploy target, branch, env, and conflicts."""
    s, ct = subject(dep, from_, to, env)
    if ct:   # <= 100 chars a line (prose commit)
        return s + ('\n\nAdd/add conflicts (old squash merge): took the source\'s version over each older deploy copy.' if conflicts else '')
    return markdown.format_doc('merge-commit', {'from': from_, 'to': to, 'env': env, 'conflicts': bool(conflicts)})


def mr_title(dep, from_, to, env):
    """The deploy MR title: the commit subject's first line, 'merge ' dropped before '<x> into', + ' (<env>)'; every path (resume too)."""
    s = (subject(dep, from_, to, env)[0].splitlines() or [f'{from_} into {to}'])[0]
    return re.sub(r'\bmerge (?=\S+ into)', '', s) + f' ({env})'


def commit_args(wt, msg, prose_ok=''):
    """crafty wt commit's argv: -ProseOk and its reason are two words, never glued onto -Message (main f561c53c)."""
    return ['wt', 'commit', '-Dir', wt, '-NoStage', '-Message', msg] + (['-ProseOk', str(prose_ok)] if prose_ok else [])


def _ok(r):
    return r.code == 0


def _host_ha(repo, rc):
    """Host project + adapter from the origin URL (else repos[].name and gitHostType)."""
    host_repo, host_type = khost.host_project(str(rc.get('name') or ''), raw=True), khost.host_type()
    url0 = util.git('remote', 'get-url', 'origin', cwd=repo).out.strip()
    m = re.match(r'^(?:https?://(?:[^@/]+@)?(?P<h>[^/]+)/|[^@]+@(?P<h2>[^:]+):)(?P<p>.+?)(?:\.git)?/?$', url0)
    if m:
        hn = m.group('h') or m.group('h2')
        host_repo = re.sub(r'^v3/', '', m.group('p').replace('/_git/', '/'))
        if hn != config.conf().git_host:
            host_type = khost.host_kind(hn)
        if host_type == 'gitlab':
            import os
            os.environ['GITLAB_HOST'] = hn
    return {'repo': host_repo, 'type': host_type}


def _direct_mrs(ha, rc, mrs, tb):
    """({n: MR}, mixed): every -Mrs MR of this repo is open and targets the deploy branch tb itself (a cherry-pick MR) -> the map; else ({}, some MR targets tb)."""
    out, hit = {}, False
    for m in mrs:
        n = re.fullmatch(r'(?:([\w.-]+))?!(\d+)', util.mr_ref(m))
        if not n or (n.group(1) and n.group(1) not in (str(rc.get('name') or ''), str(ha.get('repo') or '').split('/')[-1])):
            return {}, False
        try:
            g = khost.invoke('mr.get', {**ha, 'n': n.group(2)}, no_memo=True)
        except Exception:   # noqa: BLE001 (an unreadable MR: not a direct merge; the deploy-MR path decides)
            return {}, False
        if not g or str(g.get('target_branch')) != tb:
            return {}, hit
        hit = True
        out[n.group(2)] = g
    return out, False


def _cherry_src(repo, head, upstream, tb):
    """'' when each commit of head past origin/<tb> has an equal patch on upstream (git cherry; a trailer proves nothing), else why."""
    revs = util.git('rev-list', '--reverse', f'origin/{tb}..{head}', cwd=repo).out.split()
    if not revs:
        return f'adds no commit to origin/{tb}'
    marks = {s[1]: s[0] for s in (x.split() for x in util.git('cherry', upstream, head, f'origin/{tb}', cwd=repo).out.splitlines()) if len(s) == 2}
    for r in [r for r in revs if marks.get(r) != '-']:   # a diverged branch changes context lines: the -U0 patch of the trailer's source commit on upstream
        x = re.findall(r'\(cherry picked from commit ([0-9a-f]{40})\)', util.git('log', '-1', '--format=%B', r, cwd=repo).out)
        if x and _ok(util.git('merge-base', '--is-ancestor', x[-1], upstream, cwd=repo)) and _pid0(repo, r) and _pid0(repo, r) == _pid0(repo, x[-1]):
            marks[r] = '-'
    bad = [r for r in revs if marks.get(r) != '-']
    return f'its commit {bad[0][:8]} has no equal patch on {upstream} (an edited or conflict-resolved pick deploys only through a main-line MR)' if bad else ''


def _pid0(repo, c):
    """A commit's patch-id with zero context lines ('' unreadable): equal for a clean pick onto a diverged branch."""
    from _kit import proc
    d = util.git('show', '-U0', '--format=', c, cwd=repo).out
    return (proc.git(repo, 'patch-id', '--stable', input=d + '\n').out.split() or [''])[0] if d else ''


def _dmm(dep):
    """(merge method, its MR text) of a deploys[] row: its mergeMethod, else deploy.mergeMethod."""
    m = str(dep.get('mergeMethod') or config.setting('deploy.mergeMethod', 'merge'))
    return m, 'a merge commit, squash off' if m == 'merge' else f'merge method {m}'


def _rev(repo, ref):
    return util.git('rev-parse', '-q', '--verify', f'{ref}^{{commit}}', cwd=repo).out.strip()


def _same_path(a, b):
    try:
        return osp.normcase(osp.realpath(a)).rstrip('\\/') == osp.normcase(osp.realpath(b)).rstrip('\\/')
    except (TypeError, ValueError):
        return False


def _env_slug(rc, env_name, tb):
    """The deploy branch's env part; one repo, two deploy branches in one env (two UIs): the branch joins it."""
    two = len([d for d in rc.get('deploys') or [] if d.get('target') == env_name]) > 1
    return re.sub(r'[^\w]+', '-', env_name + (f'-{tb}' if two else ''))


def _tasks_of(refs):
    tasks = (jsonio.read_tracking() or {}).get('tasks') or {}
    return sorted(k for k, t in tasks.items() if any(m in refs for m in (t or {}).get('mrs') or []))


def _mr_word():
    mw = config.vocab().get('mrWord')
    return (mw.get(khost.host_type()) if isinstance(mw, dict) else mw) or 'MR'


# ---- merge: tag or trunk, the merge in a worktree
def _target(repo, to, branch, from_, verb='deploy merge'):
    """(repos[] row, its deploys[] row of -To, source branch) or an exit code (the refusal printed); deploy merge and deploy pick share it."""
    repos = config.repos()
    rc = next((r for r in repos if r.get('checkout') and _same_path(r['checkout'], repo)), None)

    def hit(r):
        return [d for d in (r or {}).get('deploys') or [] if (d.get('target') == to or d.get('branch') == to) and (not branch or d.get('branch') == branch)]
    if not rc:   # -Repo a worktree or another clone: the one repo whose deploys name -To
        cand = [r for r in repos if hit(r)]
        if len(cand) > 1:
            print(f"{verb}: -To {to} names deploys of {', '.join(r.get('name', '') for r in cand)}: pass -Repo <that repo's checkout>; nothing merged")
            return 2
        rc = cand[0] if cand else {}
    deps = hit(rc)
    if len(deps) > 1:
        print(f"{verb}: -To {to} names {len(deps)} deploys of {rc.get('name')} (branches {', '.join(str(d.get('branch')) for d in deps)}): pass -To {to} -Branch <one of those branches>; nothing merged")
        return 2
    dep = deps[0] if deps else {}
    if dep.get('target') == to and not dep.get('branch') and not dep.get('tag'):
        print(f'REFUSED {verb}: deploys[] target {to} has no branch (kit.local.json repos[].deploys[].branch = the branch its CI deploys from); add it or pass -To <branch>; nothing merged')
        return 1
    if not from_:
        f0 = dep.get('from')
        from_ = (f0[0] if isinstance(f0, list) and f0 else f0) or ''   # deploys[].from: one repo, two products on different main lines
        if not from_:
            ml = list(khost.main_lines(str(rc.get('name') or '')) or []) if rc else []
            tb = str(dep.get('branch') or to)
            if len(ml) > 1 and tb in ml:
                from_ = tb
            elif len(ml) > 1:
                print(f"REFUSED {verb}: {rc.get('name')} has {len(ml)} main lines ({', '.join(ml)}); set repos[].deploys[].from for -To {to} or pass -From <branch>; nothing merged")
                return 1
            from_ = from_ or str(rc.get('target') or '')
        if not from_:
            h = util.git('symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD', cwd=repo).out.strip()
            from_ = re.sub(r'^origin/', '', h).strip()
        if not from_:
            print(f'REFUSED {verb}: no source branch (origin/HEAD unknown); pass -From <branch> or set repos[].target; nothing merged')
            return 1
        print(f'source branch: {from_}')
    return rc, dep, from_


@stops.carries_mrs('deploy merge')
def deploy_merge(*, repo, to, from_='', commit='', branch='', check='', push=False, mr=False, mrs: list = None, decision='',
                 wait_minutes: int = None, history: int = 300, agent='', prose_ok='', picks: dict = None):
    """Merge feature branch or cherry-pick commit into deploy target branch cleanly (handling MRs and decision pins); picks: {pick MR ref: its source MR refs} (deploy pick)."""
    wait_minutes = util.fparam('deploy.mergeWaitMinutes') if wait_minutes is None else wait_minutes
    mrs = config.split_list(mrs or [])
    t = _target(repo, to, branch, from_)
    if isinstance(t, int):
        return t
    rc, dep, from_ = t
    src, pin = f'origin/{from_}', ''   # no -Commit: the source line's head (lost in the _target split)
    tb = str(dep.get('branch') or to)
    direct, direct_ha = {}, {}   # -Mrs that target the deploy branch itself (a cherry-pick MR): merged as they are, no deploy MR
    if mr and mrs and not dep.get('tag') and tb != from_:
        direct_ha = _host_ha(repo, rc)
        direct, mixed = _direct_mrs(direct_ha, rc, mrs, tb)
        if mixed:
            print(f'REFUSED deploy merge: -Mrs mixes MRs to {tb} with other MRs: run them separately; nothing merged')
            return 1
    if direct:   # every commit must have an equal patch on the source line; -Commit = an MR head or a source-line commit
        if check:
            print(f'REFUSED deploy merge: -Check builds a merge worktree; a cherry-pick MR to {tb} is checked by its own pipeline: drop -Check; nothing merged')
            return 1
        util.git('fetch', '-q', 'origin', from_, tb, cwd=repo)
        for n, g in direct.items():
            util.git('fetch', '-q', 'origin', str(g.get('source_branch') or ''), cwd=repo)
            why = _cherry_src(repo, str(g.get('sha') or ''), f'origin/{from_}', tb)
            if why:
                print(f'REFUSED deploy merge: !{n} targets {tb} but {why}; nothing merged')
                return 1
            pin = str(g.get('sha'))
        cr = _rev(repo, commit) if commit else ''
        if commit and (not cr or (cr not in [str(g.get('sha')) for g in direct.values()] and not _ok(util.git('merge-base', '--is-ancestor', cr, f'origin/{from_}', cwd=repo)))):
            print(f'REFUSED deploy merge: -Commit {commit} is neither the head of a -Mrs MR nor a commit of origin/{from_}; nothing merged')
            return 1
        print(f"direct: {', '.join('!' + n for n in direct)} target {tb} (cherry-pick of {from_}); merged as they are, no deploy MR")
    elif commit:   # -Commit: deploy one main-line commit, never a hand-pushed pin branch (retro 2026-11-25)
        util.git('fetch', '-q', 'origin', from_, cwd=repo)
        pin = _rev(repo, commit)
        if not pin:
            print(f'REFUSED deploy merge: -Commit {commit} is no commit in {repo}; fetch it first; nothing merged')
            return 1
        if not _ok(util.git('merge-base', '--is-ancestor', pin, f'origin/{from_}', cwd=repo)):
            print(f'REFUSED deploy merge: -Commit {commit} is not on origin/{from_} (only a commit of the source branch deploys); nothing merged')
            return 1
        src = pin
        print(f'pinned: {pin[:8]} of {from_}')
    # a pinned word deploys only its pin (owner 2026-11-25): a commit at or before its commit, only its MRs
    pinned_by = pin_word(str(dep.get('target') or to), decision, str(rc.get('name') or ''))
    wp, why = pin_refusal(pinned_by, mrs, picks, [str(dep.get('target') or to)])   # a pick MR: the word covers its source MRs
    if why:
        print(f'REFUSED deploy merge: {why}; nothing merged')
        return 1
    if wp.get('commit'):
        wc = _rev(repo, wp['commit'])
        if direct:   # every pick of every MR has an equal patch at or before the pin
            bad = not wc or any(_cherry_src(repo, str(g.get('sha') or ''), wc, tb) for g in direct.values())
        else:
            bad = not wc or not pin or not _ok(util.git('merge-base', '--is-ancestor', pin, wc, cwd=repo))
        if bad:
            print(f"REFUSED deploy merge: word {pinned_by} is pinned at {wp['commit']}{', not a commit of ' + repo if not wc else '; pass -Commit <it or an older commit>'}; nothing merged")
            return 1
    if wp.get('pinned') and not wp.get('commit') and not pin:
        print(f"REFUSED deploy merge: word {pinned_by} is pinned to MRs ({', '.join(wp.get('mrs') or [])}); pass -Commit (the newest commit they need); nothing merged")
        return 1
    for s in [str(g.get('sha')) for g in direct.values()] or [src]:
        if why := carries_left_out(pinned_by, str(dep.get('target') or to), rc, repo, s, '' if dep.get('tag') or tb == from_ else tb, from_, bool(direct)):
            print(f'REFUSED deploy merge: {why}; nothing merged')
            return 1
    # the word is used here, at the first merge, never at opsy's pre-check; its env's later targets and resumes (any run id) pass until deploy record
    w_env = str(dep.get('target') or to)
    if why := deploy_word(w_env, decision, agent if decision else '', use=bool(decision), repo=str(rc.get('name') or ''))[1]:   # no id: a spent word never outranks a recorded no
        print(f'REFUSED deploy merge -To {w_env}: {why}; nothing merged')
        return 1
    if direct:
        dmm, dmm_text = _dmm(dep)
        c = dict(repo=repo, env_name=w_env, decision=decision, agent=agent, rc=rc, ha=direct_ha, to=tb, from_=from_, dmm=dmm, dmm_text=dmm_text,
                 wait_minutes=wait_minutes, mrs=mrs, picks=picks, heads={n: str(g.get('sha')) for n, g in direct.items()})
        for n, g in direct.items():   # the first failure stops: no later MR lands on a half-applied branch
            if _merge_on_green(c, n, g.get('web_url') or khost.invoke('mr.url', {**direct_ha, 'n': n}), None, ''):
                return 1
        return 0
    if dep.get('tag'):
        return _tag(repo, dep, from_, src, to, push, dict(repo=repo, rc=rc, env_name=w_env, to='', decision=decision, agent=agent, mrs=mrs, picks=picks, ha={}))
    env_name = str(dep.get('target') or to)
    if dep.get('branch'):
        to = str(dep['branch'])
    if to == from_:
        print(f'trunk: {to} deploys from itself, nothing to merge (deploy record, pokey.py deployed)')
        return 0
    bp = str(dep.get('branchPrefix') or config.setting('deploy.branchPrefix', 'deploy/'))
    dmm, dmm_text = _dmm(dep)
    env_slug = _env_slug(rc, env_name, to)
    if push:
        print(f'REFUSED deploy merge: -Push would push straight to {to} (a deploy branch). It changes only through a deploy MR; re-run with -Mr (pushes {bp}{env_slug}, opens the MR ({dmm_text}), merges on a green pipeline).')
        return 1
    ha, open_ = {}, None
    if mr:
        ha = direct_ha or _host_ha(repo, rc)
        # a re-run after a cut wait (2026-11-23 !651): the open deploy MR of this env resumes, no second branch or MR
        try:
            listed = list(khost.invoke('mr.list', {**ha, 'state': 'opened', 'target_branch': to, 'per_page': 50}, no_memo=True) or [])
        except Exception as e:   # noqa: BLE001 (any host failure: nothing done)
            print(f'deploy merge: open deploy MRs unreadable ({e}): nothing done, run it again')
            return 1
        rx = '^' + re.escape(bp + env_slug) + r'(?:-(?:\d{8}-\d{6}|\d{4,}))?$'
        mine = [x for x in listed if x and re.match(rx, str(x.get('source_branch') or '')) and str(x.get('target_branch')) == to]
        open_ = max(mine, key=lambda x: int(x.get('iid') or 0)) if mine else None
    ctx = dict(repo=repo, rc=rc, dep=dep, from_=from_, to=to, src=src, pin=pin, env_name=env_name, env_slug=env_slug, bp=bp, dmm=dmm,
               dmm_text=dmm_text, ha=ha, mr=mr, mrs=mrs, decision=decision, agent=agent, check=check, history=history, prose_ok=prose_ok,
               wait_minutes=wait_minutes)
    if open_:
        iid, br = str(open_.get('iid')), str(open_.get('source_branch'))
        util.git('fetch', '-q', 'origin', from_, br, cwd=repo)
        if not _ok(util.git('merge-base', '--is-ancestor', src, f'origin/{br}', cwd=repo)):
            print(f"deploy MR !{iid} ({br}) is open but lacks {'the pinned ' + pin[:8] if pin else 'origin/' + from_} (stale): close it, then run this again; nothing merged")
            return 1
        if pin and util.git('merge-base', f'origin/{br}', f'origin/{from_}', cwd=repo).out.strip() != pin:
            print(f'deploy MR !{iid} ({br}) is open with {from_} commits past the pinned {pin[:8]}: close it, then run this again; nothing merged')
            return 1
        url = open_.get('web_url') or khost.invoke('mr.url', {**ha, 'n': iid})
        print(f'deploy MR: {url} ({br} -> {to}; resumed: open from an earlier run)')
        return _merge_on_green(ctx, iid, url, None, '')
    return _branch(ctx)


def _tag(repo, dep, from_, src, to, push, c):
    if not _ok(util.git('fetch', '-q', 'origin', from_, cwd=repo)):   # a stale origin/<From> would ship old code
        print(f'fetch origin {from_} FAILED (offline or wrong -From): no tag')
        return 1
    tag_t = str(dep['tag'])
    if '{date}' in tag_t:
        print(f'WARNING: deploys[].tag {tag_t}: {{date}} is retired (no date in a ref name): use {{n}}; it gives the sha7 now')
    sha7 = util.git('rev-parse', '--short=7', src, cwd=repo).out.strip()
    tag = tag_t.replace('{n}', sha7).replace('{date}', sha7)   # the same head twice: the same tag
    had = _rev(repo, f'refs/tags/{tag}')
    if not had and util.git('ls-remote', '--tags', 'origin', f'refs/tags/{tag}', cwd=repo).out.strip():
        util.git('fetch', '-q', 'origin', f'refs/tags/{tag}:refs/tags/{tag}', cwd=repo)
        had = _rev(repo, f'refs/tags/{tag}')
    if had and had != util.git('rev-parse', src, cwd=repo).out.strip():
        print(f'tag {tag} exists on another commit: nothing tagged')
        return 1
    if not had and not _ok(util.git('tag', '-a', tag, src, '-m', f'deploy {to} {paths.kit_stamp()}', cwd=repo)):
        print(f'tag {tag} FAILED')
        return 1
    if not push:
        print(f'tagged {tag}: git -C {repo} push origin {tag}')
        return 0
    on = {x.split('refs/tags/')[-1].replace('^{}', '') for x in util.git('ls-remote', '--tags', 'origin', cwd=repo).out.splitlines()} if stops.stops() else set()   # a refused run leaves its tag here only: never live
    here = set(util.git('tag', '--list', cwd=repo).out.split())
    new = [f'refs/tags/{t}:refs/tags/{t}' for t in sorted(on - here) if re.fullmatch('.*'.join(map(re.escape, re.split(r'\{(?:n|date)\}', tag_t))), t)]
    if any(not _ok(util.git('fetch', '-q', 'origin', *new[i:i + 100], cwd=repo)) for i in range(0, len(new), 100)):   # pushed from another machine: the fetch of a branch brings no tags, and one of them may be what is live
        print(f'REFUSED deploy merge: a stop is open and git fetch of {len(new)} deploy tag(s) failed: what is live is unknown; run it again; {tag} not pushed')
        return 1
    last = [t for t in util.git('tag', '--list', re.sub(r'\{(n|date)\}', '*', tag_t), '--merged', src, '--sort=-creatordate', cwd=repo).out.split() if t != tag and t in on]
    ships = had or f'refs/tags/{tag}'   # both judge the tag: a fetch in between moves src
    if why := _late_no(c, ships) or stopped_inside(repo, c['rc'].get('name'), ships, last[0] if last else ''):
        print(f'REFUSED deploy merge: {why}; {tag} not pushed')
        return 1
    if why := _row(c, [f'tag {tag}'], claim=True):
        print(f'REFUSED deploy merge: {why}; {tag} not pushed')
        return 1
    r = util.git('push', 'origin', tag, cwd=repo)
    util.emit([x for x in (r.out, r.err) if x])
    if not _ok(r):
        print(f'push of {tag} FAILED')
        q = util.git('ls-remote', '--tags', 'origin', f'refs/tags/{tag}', cwd=repo)
        if _ok(q) and not q.out.strip():   # surely not there: the word is free for the next head
            from crafty.lib import process_gates
            process_gates.deploy_row_free(c['decision'], str(c['rc'].get('name') or osp.basename(repo)), c['env_name'], c['to'])
        return 1
    print(f'pushed {tag}')
    from bossy.lib.practice_capture import record_action
    record_action('deploy.merge', [f'{osp.basename(repo)}:{tag}'], util.git('rev-parse', src, cwd=repo).out.strip(), to=to)
    return 0


def _branch(c):
    """A fresh (or resumed, resolved) merge worktree -> commit -> push + deploy MR (-Mr)."""
    repo, to, src, from_ = c['repo'], c['to'], c['src'], c['from_']
    name = 'deploymerge-' + re.sub(r'[^\w]+', '-', to)
    br = c['bp'] + c['env_slug']
    old_head = (util.git('ls-remote', '--heads', 'origin', f'refs/heads/{br}', cwd=repo).out.strip().split() or [''])[0]
    wt = deploy_resolved(repo, br, src, to)
    if wt.startswith('REFUSED'):
        print(wt)
        return 1
    if wt:
        print(f'worktree: {wt} (resumed: its committed conflict resolution of {from_})')
        ahead = util.git('rev-list', '--count', f'origin/{to}..{src}', cwd=wt).out.strip()
    else:
        wt = deploy_reusable(repo, br, to)   # the reset below writes only the changed files (a new checkout: the whole tree, 0.6 GB)
        if wt:
            print(f'worktree: {wt} (reused: an earlier merge, nothing of its own)')
        else:
            util.git('branch', '-D', br, cwd=repo)   # a stale local copy: wt new starts from origin
            out = util.kit_cmd('dev', ['wt', 'new', '-Repo', repo, '-Branch', br, '-Target', to, '-Name', name, '-Override', 'deploy merge: a dedicated worktree']).out
            wt = next((m.group(1).strip() for m in re.finditer(r'(?m)^worktree:\s+(.+)$', out)), '')
            if not wt:
                raise RuntimeError(f'crafty.py wt new failed: {out}')
            print(f'worktree: {wt}')
        if not _ok(util.git('fetch', '-q', 'origin', from_, to, cwd=wt)):
            print(f'fetch origin {from_} {to} FAILED (wrong -From/-To or offline); worktree kept: {wt}')
            return 1
        util.git('reset', '-q', '--hard', f'origin/{to}', cwd=wt)   # a reused branch restarts at To
        r = util.git('rev-list', '--count', f'origin/{to}..{src}', cwd=wt)
        ahead = r.out.strip()
        if not _ok(r) or not ahead.isdigit():
            print(f"rev-list origin/{to}..{src} FAILED: '{ahead}'; worktree left at {wt}")
            return 1
        if int(ahead) == 0:
            print(f'nothing to merge: origin/{to} has all of {src} (worktree kept for the next merge)')
            return 0
        mo = util.git('merge', '--no-ff', '--no-commit', src, cwd=wt)
        util.emit(('\n'.join(x for x in (mo.out, mo.err) if x)).splitlines()[-3:])
        conf = [x for x in util.git('diff', '--name-only', '--diff-filter=U', cwd=wt).out.splitlines() if x]
        if not _ok(mo) and not conf:
            print(f'merge FAILED (not a conflict) in {wt}')
            return 1
        left = []
        for f in conf:
            theirs = util.git('rev-parse', f'origin/{to}:{f}', cwd=wt)
            theirs = theirs.out.strip() if _ok(theirs) else ''
            from_has = _ok(util.git('rev-parse', '-q', '--verify', f'{src}:{f}', cwd=wt))   # modify/delete: no --theirs
            known = False
            if theirs and from_has:
                for cm in util.git('rev-list', '-n', c['history'], src, '--', f, cwd=wt).out.split():
                    if util.git('rev-parse', f'{cm}:{f}', cwd=wt).out.strip() == theirs:
                        known = True
                        break
            if known:
                util.git('checkout', '--theirs', '--', f, cwd=wt)
                util.git('add', '--', f, cwd=wt)
                print(f'auto: {f} (deploy copy = an older {from_} version -> took {from_})')
            else:
                left.append(f)
        if left:
            print('UNRESOLVED (deploy branch has its own changes): ')
            util.emit([f'  {f}' for f in left])
            print(f'Resolve in {wt} (a devy or a person: git add, crafty.py wt commit -Dir {wt} -NoStage; no push), then hand it back: the same deploy merge command again resumes this worktree, pushes {br} and opens the deploy MR; never push to {to}.')
            return 1
        msg = commit_message(c['dep'], from_, to, c['env_name'], conf)
        r = util.kit_cmd('dev', commit_args(wt, msg, c['prose_ok']))
        util.emit(r.out.splitlines())
        if not _ok(r):
            print(f'commit FAILED (hooks?) in {wt}')
            return 1
    if c['check']:
        r = util.kit_cmd('dev', ['check', '-Dir', osp.join(wt, c['check'])])
        util.emit(r.out.splitlines())
        if not _ok(r):
            print('compile FAILED - not pushing')
            return 1
    return _open_mr(c, wt, br, old_head, ahead)


# ---- mr: deploy/<env> pushed, the deploy MR opened (deploy.mergeMethod), merged on green
def _open_mr(c, wt, br, old_head, ahead):
    to, from_, ha = c['to'], c['from_'], c['ha']
    if not c['mr']:
        print(f'ready (nothing pushed): review {wt}; the deploy MR: the same command with -Mr (resumes this worktree)')
        return 0
    if why := _row(c):   # its first deploy MR merged or is open elsewhere: a second one is a second deploy
        print(f'REFUSED deploy merge: {why}; nothing pushed, worktree kept: {wt}')
        return 1
    from bossy.lib.deploys import NO_FETCH
    if not _ok(util.git('fetch', '-q', 'origin', to, cwd=wt)) and stops.stops():
        print(f'REFUSED deploy merge: {NO_FETCH}; nothing pushed, worktree kept: {wt}')
        return 1
    if not _ok(util.git('merge-base', '--is-ancestor', f'origin/{to}', 'HEAD', cwd=wt)):
        print(f'origin/{to} moved while merging - re-run')
        return 1
    if why := stopped_inside(wt, c['rc'].get('name') or osp.basename(c['repo']), 'HEAD', f'origin/{to}'):
        print(f'REFUSED deploy merge: {why}; nothing pushed, worktree kept: {wt}')
        return 1
    r = util.git('push', '-q', f'--force-with-lease=refs/heads/{br}:{old_head}', 'origin', f'HEAD:refs/heads/{br}', cwd=wt)   # only the head seen above
    if not _ok(r):
        print(f'push of {br} FAILED (exit {r.code}): no deploy MR; worktree kept: {wt}')
        return 1
    refs = [util.mr_ref(m) for m in c['mrs']]
    task_ids, mw = _tasks_of(refs), _mr_word()
    body = (f"Deploy {mw}: {from_} into {to} (bossy.py deploy merge; {c['dmm_text']}).\n\n- Env: {c['env_name']}\n- {mw}s: {', '.join(refs) or 'none given'}"
            f"\n- Tasks: {', '.join(task_ids) or 'none tracked'}\n- Deploy decision: {c['decision'] or 'none given (deploy.trigger rule)'}"
            f"\n- Commits from {from_}: {ahead}" + (f"\n- Pinned commit: {c['pin']}" if c['pin'] else ''))
    made = khost.invoke('mr.create', {**ha, 'source': br, 'target': to, 'title': mr_title(c['dep'], from_, to, c['env_name']), 'body': body, 'method': c['dmm']}) or {}
    iid = str(made.get('iid') or '')
    if not iid:
        print(f"deploy MR create FAILED for {br} -> {to} (host {ha.get('type')}, repo {ha.get('repo')}): open it by hand ({c['dmm_text']}); worktree kept: {wt}")
        return 1
    url = made.get('web_url') or khost.invoke('mr.url', {**ha, 'n': iid})
    print(f'deploy MR: {url} ({br} -> {to})')
    return _merge_on_green(c, iid, url, made, ahead)


def _merge_on_green(c, iid, url, made, ahead):
    to, from_, ha, dmm, rc = c['to'], c['from_'], c['ha'], c['dmm'], c['rc']
    if made and made.get('squash') is True and dmm != 'squash':   # squash: a GitLab MR field
        print(f'deploy MR {url} has squash ON (the project forces it?): turn it off, then merge it by hand on green; not merged')
        return 1
    if why := _row(c, list(c.get('heads') or [iid]), claim=True):
        print(f'REFUSED deploy merge: {why}; {url} not merged')
        return 1
    no_ci = ((rc.get('ci') or {}).get('mrPipelines')) is False
    end = time.time() + c['wait_minutes'] * 60
    bk, cur, st, cs = {}, None, '', 'none'
    from crafty.lib import process_gates
    while True:   # wait for its pipeline, then its mergeability: success merges, any other end state stops; an unchanged status backs off
        cur = khost.invoke('mr.get', {**ha, 'n': iid}, no_memo=True)
        hp = (cur or {}).get('head_pipeline')
        st = str((hp or {}).get('status') or '')
        cs = khost.ci_state(st) if hp else 'none'
        ms = str((cur or {}).get('detailed_merge_status') or '').lower()
        green = no_ci or cs == 'success'
        stop = not no_ci and khost.ci_word(st) in ('skipped', 'manual')   # never merged below: no mergeability wait
        if (cur and cur.get('state') != 'opened') or cs in ('failed', 'canceled') or stop or (green and ms not in COMPUTING) or time.time() > end:
            break
        # a fresh MR is not mergeable until the host computes it: merging then fails (2026-11-13, again in retro digest-17)
        process_gates.wait_backoff(bk, f'{st} {ms}', float(util.param('deploy.mergeSettleSec' if green else 'deploy.mergePollSec')), end)
    state = (cur or {}).get('state')
    if state == 'merged':
        print(f'deploy MR {url} already merged')
        return 0
    if state != 'opened':
        print(f"deploy MR {url} is {state if cur else 'unreadable'}: not merged")
        return 1
    if not no_ci and cs != 'success':
        late = f" after {c['wait_minutes']:g} min" if time.time() > end else ''
        tail = '; re-run the same command: it resumes this MR' if cs not in ('failed', 'canceled') else f' (crafty.py pipes -Mrs {url}; merge it on green)'
        print(f"deploy MR {url} pipeline {st or 'none'}{late}: not merged{tail}")
        return 1
    want = (c.get('heads') or {}).get(str(iid))   # a cherry-pick MR: the head checked against the source line is the head merged
    if want and str(cur.get('sha')) != want:
        print(f"deploy MR {url} head moved ({str(cur.get('sha'))[:8]}, checked {want[:8]}): run it again; not merged")
        return 1
    if why := _late_no(c, str(cur.get('sha') or '')):   # a no, on the env or on one MR, given while it waited for green
        print(f'REFUSED deploy merge: {why}; {url} not merged')
        return 1
    from bossy.lib.deploys import NO_FETCH
    sha = str(cur.get('sha') or '')
    if stops.stops() and not _rev(c['repo'], sha):   # a head already here needs no fetch: its branch may be gone or in a fork
        util.git('fetch', '-q', 'origin', str(cur.get('source_branch') or ''), cwd=c['repo'])
        if not _rev(c['repo'], sha):
            print(f"REFUSED deploy merge: a stop is open and the head of {url} ({sha[:8]}) is not in {c['repo']}: what would ship is unknown; fetch it there, then run it again; not merged")
            return 1
    if stops.stops() and not _ok(util.git('fetch', '-q', 'origin', to, cwd=c['repo'])):   # what is live and the head to merge: the remote's, not the last fetched ones
        print(f'REFUSED deploy merge: {NO_FETCH}; {url} not merged')
        return 1
    if why := stopped_inside(c['repo'], rc.get('name'), _rev(c['repo'], str(cur.get('sha'))), f'origin/{to}'):   # a stop while it waited; a pick MR named by hand; a head this checkout lacks is unknown
        print(f'REFUSED deploy merge: {why}; {url} not merged')
        return 1
    t0 = time.time()
    done = khost.invoke('mr.merge', {**ha, 'n': iid, 'method': dmm, 'sha': cur.get('sha'), 'deployMr': True}) or {}
    for i in range(30):   # the host merges asynchronously: 'opened' for some seconds after an accepted merge call
        if str(done.get('state')) == 'merged':
            break
        if i:
            time.sleep(float(util.param('deploy.mergeSettleSec')))
        done = khost.invoke('mr.get', {**ha, 'n': iid}, no_memo=True) or {}
        if done and done.get('state') not in ('opened', 'locked'):
            break
    if done.get('state') == 'merged':
        try:
            from _kit import params
            params.add_obs('deploy.mergeSettleSec', time.time() - t0)
        except Exception:   # noqa: BLE001 (a learned value never fails the merge)
            pass
    if done.get('state') != 'merged':
        print(f"deploy MR {url} merge FAILED (state {done.get('state')}): merge it by hand ({c['dmm_text']})")
        return 1
    msha = str(done.get('merge_commit_sha') or done.get('squash_commit_sha') or '')
    print(f"merged deploy MR {url} into {to} (merge commit{' ' + msha[:8] if msha else ''}{f', {ahead} commits from {from_}' if ahead else ''})")
    # a deploy schedule names this branch: its one watch loop polls it with the others
    sched = None
    for f in glob.glob(osp.join(glob.escape(paths.kit_path('deploys', create=True)), 'schedule-*.json')):
        d = jsonio.read_json(f)
        if isinstance(d, dict) and any(i.get('repo') == rc.get('name') and i.get('branch') == to and i.get('status') == 'pending' for i in d.get('items') or []):
            sched = d
            break
    if not no_ci and sched:
        sn = next(i.get('name') for i in sched['items'] if i.get('repo') == rc.get('name') and i.get('branch') == to)
        print(f"Next: python -X utf8 {osp.join(paths.KITLIB, 'bossy', 'bossy.py')} deploy watch -Env {','.join(sched.get('envs') or [])} -Started {sn}={msha[:8] or '<merge sha>'} (one loop for the schedule's pipelines; run it in the background)")
    elif not no_ci:
        print(f"Next: python -X utf8 {osp.join(paths.KITLIB, 'crafty', 'crafty.py')} pipes -Repo {rc.get('name')} -Branch {to}{' -Sha ' + msha[:8] if msha else ''} (polls the host up to deploy.pipelineWaitMinutes; JSON done + status; run it in the background)")
    return 0


# ---- pick: main-line MRs cherry-picked onto a deploy branch (a critical env), merged through the cherry-pick MR path above
def _pick_commits(repo, g):
    """The source-line commits a merged MR landed, oldest first: its squash commit, a merge commit's own side, else diff_refs base..head; [] unknown."""
    sq, mc = str(g.get('squash_commit_sha') or ''), str(g.get('merge_commit_sha') or '')
    if sq:
        return [sq]
    if mc and len(util.git('rev-list', '--parents', '-n', '1', mc, cwd=repo).out.split()) > 2:
        return util.git('rev-list', '--reverse', '--no-merges', f'{mc}^1..{mc}', cwd=repo).out.split()
    base, tip = str((g.get('diff_refs') or {}).get('base_sha') or ''), mc or str(g.get('sha') or '')
    return util.git('rev-list', '--reverse', '--no-merges', f'{base}..{tip}', cwd=repo).out.split() if base and tip else []


@stops.carries_mrs('deploy pick')
def deploy_pick(*, repo, to, mrs, branch='', from_='', decision='', agent='', wait_minutes: int = None):
    """deploy pick: main-line MRs cherry-picked onto the env's deploy branch (merge-tree + commit-tree: no worktree), pushed as
    <prefix><env>-pick-<iids>, the MR into the deploy branch opened (or resumed), then merged by deploy_merge's cherry-pick path."""
    refs = [util.mr_ref(m) for m in config.split_list(mrs or [])]
    if not refs:
        cli.stop('usage: deploy pick -Repo <checkout> -To <env> -Mrs <main-line MR refs> [-Branch <row branch>] [-Decision <id> -Agent <you>]')
    t = _target(repo, to, branch, from_, 'deploy pick')
    if isinstance(t, int):
        return t
    rc, dep, from_ = t
    tb, env_name = str(dep.get('branch') or to), str(dep.get('target') or to)
    if dep.get('tag') or tb == from_:
        print(f"REFUSED deploy pick: -To {to} {'deploys by tag' if dep.get('tag') else 'deploys from ' + from_ + ' itself'}: no deploy branch to pick onto; nothing picked")
        return 1
    wp, why = pin_refusal(pin_word(env_name, decision, str(rc.get('name') or '')), refs, envs=[env_name])
    if why := why or deploy_word(env_name, decision, repo=str(rc.get('name') or ''))[1]:   # a spent word is refused before any push; deploy_merge uses it
        print(f'REFUSED deploy pick -To {env_name}: {why}; nothing picked')
        return 1
    if not _ok(util.git('fetch', '-q', 'origin', from_, tb, cwd=repo)):
        print(f'fetch origin {from_} {tb} FAILED (offline or wrong -To): nothing picked')
        return 1
    ha, picks, iids = _host_ha(repo, rc), [], []
    for m in refs:
        n = re.fullmatch(r'(?:[\w.-]+)?!(\d+)', m)
        g = (khost.invoke('mr.get', {**ha, 'n': n.group(1)}, no_memo=True) or {}) if n else {}
        cs = _pick_commits(repo, g) if g.get('state') == 'merged' and str(g.get('target_branch')) == from_ else []
        on = _rev(repo, wp['commit']) if wp.get('commit') else f'origin/{from_}'   # a commit-pinned word: at or before its commit
        off = [c for c in cs if not on or not _ok(util.git('merge-base', '--is-ancestor', c, on, cwd=repo))]
        if not cs or off:
            why = (f"commit {off[0][:8]} is not on {wp.get('commit') or 'origin/' + from_}" if off else f"no MR merged into {from_} ({g.get('state') or 'unreadable'}, into {g.get('target_branch')})"
                   if g.get('state') != 'merged' or str(g.get('target_branch')) != from_ else 'its landed commits are unknown (no squash or merge commit, no diff_refs)')
            print(f'REFUSED deploy pick: {m}: {why}; nothing picked')
            return 1
        picks += [c for c in cs if c not in picks]
        iids.append(n.group(1))
    todo = [c for c in picks if not _ok(util.git('merge-base', '--is-ancestor', c, f'origin/{tb}', cwd=repo))
            and not util.git('cherry', f'origin/{tb}', c, f'{c}^', cwd=repo).out.startswith('-')]   # on it, or an equal patch is
    if not todo:
        print(f"nothing to pick: origin/{tb} already has every commit of {', '.join(refs)}")
        return 0
    head = _rev(repo, f'origin/{tb}')
    for c in todo:
        r = util.git('merge-tree', '--write-tree', '--name-only', '--no-messages', f'--merge-base={c}^', head, c, cwd=repo)
        tree = (r.out.split() or [''])[0]
        if not _ok(r) or not tree:
            print(f"REFUSED deploy pick: {c[:8]} does not apply cleanly on origin/{tb} ({', '.join(r.out.split()[1:6]) or r.err.strip()}): an edited pick deploys only through a main-line MR; nothing pushed")
            return 1
        msg = util.git('log', '-1', '--format=%B', c, cwd=repo).out.rstrip() + f'\n\n(cherry picked from commit {c})'
        head = util.git('commit-tree', tree, '-p', head, '-m', msg, cwd=repo).out.strip()
        if not head:
            print(f'REFUSED deploy pick: commit-tree of {c[:8]} failed; nothing pushed')
            return 1
    why = _cherry_src(repo, head, f'origin/{from_}', tb)
    if why:
        print(f'REFUSED deploy pick: the pick {why}; nothing pushed')
        return 1
    if why := carries_left_out(pin_word(env_name, decision, str(rc.get('name') or '')), env_name, rc, repo, head, tb, from_, True):
        print(f'REFUSED deploy pick -To {env_name}: {why}; nothing pushed')
        return 1
    bp = str(dep.get('branchPrefix') or config.setting('deploy.branchPrefix', 'deploy/'))
    br, dmm = f"{bp}{_env_slug(rc, env_name, tb)}-pick-{'-'.join(iids)}", _dmm(dep)[0]
    try:
        open_ = [x for x in khost.invoke('mr.list', {**ha, 'state': 'opened', 'target_branch': tb, 'per_page': 50}, no_memo=True) or [] if x and str(x.get('source_branch')) == br]
    except Exception as e:   # noqa: BLE001 (any host failure: nothing done)
        print(f'deploy pick: open MRs unreadable ({e}): nothing pushed, run it again')
        return 1
    if why := _row(dict(repo=repo, rc=rc, env_name=env_name, to=tb, decision=decision, ha=ha), [str(x.get('iid')) for x in open_[:1]]):
        print(f'REFUSED deploy pick -To {env_name}: {why}; nothing pushed')
        return 1
    if open_:
        iid = str(open_[0].get('iid'))
        print(f'pick MR: !{iid} ({br} -> {tb}; resumed: open from an earlier run)')
    else:
        old = (util.git('ls-remote', '--heads', 'origin', f'refs/heads/{br}', cwd=repo).out.split() or [''])[0]
        if not _ok(util.git('push', '-q', f'--force-with-lease=refs/heads/{br}:{old}', 'origin', f'{head}:refs/heads/{br}', cwd=repo)):
            print(f'push of {br} FAILED: no pick MR')
            return 1
        mw = _mr_word()
        body = (f"Pick {mw}: {', '.join(refs)} cherry-picked from {from_} onto {tb} (bossy.py deploy pick).\n\n- Env: {env_name}\n- Commits: {', '.join(c[:8] for c in todo)}"
                f"\n- Tasks: {', '.join(_tasks_of(refs)) or 'none tracked'}\n- Deploy decision: {decision or 'none given (deploy.trigger rule)'}")
        made = khost.invoke('mr.create', {**ha, 'source': br, 'target': tb, 'title': f"chore(deploy): pick {', '.join(refs)} into {tb} ({env_name})", 'body': body, 'method': dmm}) or {}
        iid = str(made.get('iid') or '')
        if not iid:
            print(f'pick MR create FAILED for {br} -> {tb}: open it by hand, then deploy merge -Repo {repo} -To {to} -Mr -Mrs !<its iid>')
            return 1
        print(f"pick MR: {made.get('web_url') or '!' + iid} ({br} -> {tb})")
    ref = f"{rc.get('name') or ''}!{iid}"
    return deploy_merge(repo=repo, to=to, branch=branch, from_=from_, mr=True, mrs=[ref], decision=decision, wait_minutes=wait_minutes, agent=agent, picks={ref: refs})


# ---- resume: an UNRESOLVED merge's worktree, resolved and committed by a devy or a person, handed back (2026-12-02)
def _branch_wt(repo, br):
    """The worktree that has br checked out, or ''."""
    p = cur = ''
    for line in util.git('worktree', 'list', '--porcelain', cwd=repo).out.splitlines():
        if line.startswith('worktree '):
            cur = line[9:]
        elif line == f'branch refs/heads/{br}':
            p = cur
            break
    return p if p and osp.exists(p) else ''


def deploy_reusable(repo, br, to):
    """An earlier merge's worktree on br, clean and with no commit outside origin/<to> (deploy_resolved fetched it), or ''."""
    p = _branch_wt(repo, br)
    if not p or util.git('status', '--porcelain', cwd=p).out.strip():
        return ''
    return p if util.git('rev-list', '--count', f'origin/{to}..HEAD', cwd=p).out.strip() == '0' or _pushed(p, br) else ''


def _pushed(p, br):
    """Every commit of HEAD is on origin/<br> (an earlier merge's push, e.g. squash-merged): a reset loses nothing."""
    if not _ok(util.git('fetch', '-q', 'origin', br, cwd=p)):
        return False
    return util.git('rev-list', '--count', f'origin/{br}..HEAD', cwd=p).out.strip() == '0'


def deploy_resolved(repo, br, src, to):
    """Locate a clean local checkout holding origin/<to> and src, returning '' or REFUSED if own commits would be lost."""
    p = _branch_wt(repo, br)
    if not p:
        return ''
    util.git('fetch', '-q', 'origin', to, cwd=p)
    own = util.git('rev-list', '--count', f'origin/{to}..HEAD', cwd=p).out.strip()
    if own == '0' or not own.isdigit():   # nothing of its own: a fresh start loses nothing
        return ''
    if util.git('status', '--porcelain', cwd=p).out.strip():
        return f'REFUSED deploy merge: {p} ({br}) has uncommitted changes: commit the resolution (crafty.py wt commit -Dir {p} -NoStage) or remove the worktree; nothing merged'
    has_to = _ok(util.git('merge-base', '--is-ancestor', f'origin/{to}', 'HEAD', cwd=p))
    has_src = _ok(util.git('merge-base', '--is-ancestor', src, 'HEAD', cwd=p))
    if not has_to or not has_src:
        if _pushed(p, br):   # an earlier pushed merge, not a person's resolution: deploy_reusable resets it
            return ''
        why = f'origin/{to} (it moved: merge it in there)' if not has_to else f'{src} (the source moved: re-run with -Commit <the source commit it merged>)'
        return f'REFUSED deploy merge: {p} ({br}) holds {own} resolved commit(s) without {why}, or remove the worktree to start over; nothing merged'
    return p
