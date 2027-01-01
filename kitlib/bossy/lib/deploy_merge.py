"""deploy_merge: bossy.py deploy merge (lib/deploy_merge.py). Merges the main line into a deploy branch through a deploy MR (-Mr:
deploy/<env> pushed, reused per env; MR per deploy.mergeMethod, merged on green), or tags it (deploys[].tag, {n} = the deployed head's sha7;
-Push pushes the tag). A deploy branch itself is never pushed to. Owner 2026-11-24: no date or counter in a ref.
Fixes over the ps1: the MR title comes from the commit subject on every path (the resume path crashed on an unset template, 2026-12-04:
shop-web!7045 opened by hand), line 2 of the commit <= 100 chars (80a3a54e), -ProseOk passes through to wt commit.
Usage: from bossy.lib.deploy_merge import deploy_merge (deploys.py calls it). Exit codes: 0 done / nothing to do · 1 failed / UNRESOLVED / REFUSED · 2 usage.
-Mrs that target the deploy branch itself (a cherry-pick MR) are merged as they are: each commit must be on the source line or cherry-pick a commit of it.
deploy pick (deploy_pick) makes that MR from main-line MRs (a critical env deploys one fix, never all of main), then merges it the same way.
Sections: L19-552 helpers · L555-689 list · L692-1001 merge · L1004-1160 mr · L1163-1288 pick · L1291-1354 resume"""
import collections, contextlib, glob, itertools, json, os, os.path as osp, re, time

from _kit import cli, config, host as khost, jsonio, log, markdown, net, paths, proc, stops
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
    no = f"no person's deploy word for {env} (deploy list -Env {env}, shown; their yes: decide record -Gate deploy -Item {env} -List <id>, then -Decision <id>; a pick: record their word without -List, deploy pick -Decision <id> then prints its own list to show)"
    if not decision and not deploy_supervise.auto_word(env):
        return '', no
    a = ['decide', 'check'] + (['-Id', decision] if decision else []) + ['-Gate', 'deploy', '-Item', env] + (['-Agent', agent] if agent else []) + (['-Repo', repo] if repo else []) + (['-MaxHours', '24'] if started else [])
    r = util.kit_cmd('orch', a + (['-Use'] if use else []))
    if getattr(r, 'timed_out', False):
        return '', proc.LOOKUP_TIMED_OUT
    wd = ' '.join(r.out.split())
    return (wd, '') if wd.startswith('WORD ') else ('', f"{no}: {wd or 'decide check printed nothing'}")


def pin_word(env, decision, repo=''):
    """The word whose pin limits this deploy: -Decision, else the person's word the auto check picked ('yes but not !2'); '' = the auto word alone."""
    wd, why = ('', '') if decision else deploy_word(env, '', repo=repo)
    if why == proc.LOOKUP_TIMED_OUT:   # '' would drop the pin of a 'yes but not !2'
        raise cli.Stop(why)
    m = re.match(r'WORD (\S+)', wd)
    return decision or ('' if not m or m[1] == 'config' else m[1])


def carries_left_out(decision, env, rc, repo, src, tb='', fetch='', picks=False):
    """'' when the code that would ship (src: a ref, or a call after the fetch) has none of the MRs a person left out of env (process_gates.deploy_left_out),
    whatever -Mrs names; else why not. tb: the deploy branch, what is on it already is no news; picks: src's own commits are cherry-picks (same patch counts)."""
    from crafty.lib import process_gates
    me = str(rc.get('name') or '').lower()
    left = [(r, x) for r, x in process_gates.deploy_left_out(decision, [env]) if process_gates.left_repo(x) in ('', me)]
    if not left:
        return ''
    how = 'a newer yes for it, or deploy a commit without it (deploy merge -Commit)'
    if not repo:
        return f"{left[0][0].get('id')} leaves out {left[0][1]} and {me or 'the repo'} has no checkout to check the code: {how}"
    ha = _host_ha(repo, rc)
    for b in dict.fromkeys(x for x in (fetch, tb) if x) or ['']:
        if not _ok(util.git('fetch', '-q', 'origin', *([b] if b else []), cwd=repo)):   # a stale clone lacks a new merge of it
            return f"{left[0][0].get('id')} leaves out {left[0][1]} and whether the code carries it is unknown (fetch origin {b} failed): run it again"
    head = _rev(repo, src() if callable(src) else src)

    def on(c, ref):
        return _ok(util.git('merge-base', '--is-ancestor', c, ref, cwd=repo))

    def said(text, ref):   # a commit of ref whose message says so
        return util.git('log', '-1', '--format=%H', '-F', f'--grep={text}', ref, cwd=repo).out.strip()

    def inside(c):
        rv = said(f'This reverts commit {c}', f'{c}..{head}') if on(c, head) else ''
        return (on(c, head) and not (rv and not said(f'This reverts commit {rv}', f'{rv}..{head}'))) or bool(said(f'(cherry picked from commit {c})', head))
    new = util.git('rev-list', '--no-merges', f'origin/{tb}..{head}', cwd=repo).out.split() if picks and head else []
    body = '\n'.join(util.git('log', '-1', '--format=%B', c, cwd=repo).out for c in new)
    memo = {}
    for r, x in left:
        n = str(x).split('!')[-1]
        try:
            g = khost.invoke('mr.get', {**ha, 'n': n}, no_memo=True) or {}
        except Exception:   # noqa: BLE001 (unreadable: it may be in)
            g = {}
        landed = (_pick_commits(repo, g) or [str((g.get('merge_commit_sha') if g.get('state') == 'merged' else '') or g.get('sha') or '')]) if g else []
        if not head or not [c for c in landed if c]:
            return f"{r.get('id')} leaves out {x} and whether the code carries it is unknown ({'host unreadable' if head else 'no such commit'}): run it again, or {how}"
        here = [c for c in landed if _rev(repo, c)]   # a commit this clone lacks after the fetch is not in head
        if [c for c in here if inside(c) and not (tb and on(c, f'origin/{tb}'))] or [c for c in here if new and (c in body or _pid0(repo, c) and _pid0(repo, c) in [_pid0(repo, y) for y in new])]:
            return f"{r.get('id')} (\"{str(r.get('answer'))[:60]}\", {r.get('item')}) leaves out {x}, and the code to deploy ({head[:8]}) carries it: {how}"
        try:
            why = _moved_in(repo, g, head, f'origin/{tb}' if tb else '', memo)
        except ValueError as e:
            why = f'whether the code carries its lines in another shape is unknown ({e})'
        if why:
            return f"{r.get('id')} (\"{str(r.get('answer'))[:60]}\", {r.get('item')}) leaves out {x}, and {why}: {how}"
    return ''


MOVED_CAP, MOVED_ASK = 1500, 150   # shared lines of one MR looked up in the older code, and in one git grep (a command line's length): at most 20 calls
_ANYONES = re.compile(r'^(?:import|from|using|use|package|include|#\s*include)\b.*|\b(?:return|true|false|null|none|nil|undefined|else|then|if|try|catch|finally|begin|end|do|done|fi|pass|break|continue|default|void|this|self|super)\b|[\W\d_]', re.I)
_LOCK = re.compile(r'[.-]lock(\.\w+)?"?$|\bgo\.sum$|\bnpm-shrinkwrap\.json$', re.I)   # written by a package tool


def _side(diff, only=None):
    """What a diff changes: ({file: its hunks, each the lines put in}, {file: line -> how many more go than come}, the files it adds, {(binary file, blob)}); no line that is
    anybody's. only: the lines asked for, any other is a None between them."""
    puts, net, new, blobs, f, body = {}, {}, set(), {}, '', False
    for x in diff.split('\n'):
        if x[:1] == ':' and not body and '\t' in x:
            (_, _, was, now, how), name = x.split('\t')[0].split(), x.split('\t')[1]
            if now.strip('0') and now != was and not now.startswith('e69de29bb2d1'):   # not an empty file, a mode
                blobs[name] = now
                new |= {name} if how == 'A' else set()
        elif x.startswith('diff --git '):
            body = False
        elif not body and re.match(r'(?:--- "?a|\+\+\+ "?b)/', x):
            f = re.sub(r'^("?)[ab]/', r'\1', x[4:].rstrip('\t'))
            blobs.pop(f, None)   # text: its lines tell
        elif x.startswith('@@'):
            body = True
            puts.setdefault(f, []).append([])
        elif body and x[:1] in ('+', '-'):
            t = x[1:].strip()
            if only is not None and t not in only:
                if x[0] == '+' and puts[f][-1] and puts[f][-1][-1] is not None and _ANYONES.sub('', t):
                    puts[f][-1].append(None)
                continue
            if only is None and not _ANYONES.sub('', t):
                continue
            net.setdefault(f, collections.Counter())[t] += 1 if x[0] == '-' else -1
            if x[0] == '+':
                puts[f][-1].append(t)
    return puts, net, new, set(blobs.items())


def _moved_in(repo, g, head, old, memo):
    """'' or why what ships holds an MR's change without its commits: its lines moved, renamed, folded into another file, put in by hand or half back.
    old: the code live now ('' = not known: the MR's own start). A line counts when what ships puts it in the same file, or together with the line next to
    it in any file, and no older code has it anywhere: that one is anybody's (so is a lock file's). A tenth of the MR's lines, or five, are its change;
    half of them when old is not known (its lines may be live for months). ValueError: git cannot say.
    Not seen: one line alone in another file; a smaller part than that; lines that were all edited; the first commits of an open MR put in as they are (they look
    like the MR it is stacked on)."""
    def git(*a, ok=(0,)):
        r = util.git(*a, cwd=repo)
        if r.code not in ok:
            raise ValueError(f'git {a[0]} failed: run it again')
        return r.out

    def have(c):
        if c and not _rev(repo, c):
            util.git('fetch', '-q', 'origin', c, cwd=repo)   # an open MR's branch, or one stacked on a branch that is gone
        if not c or not _rev(repo, c):
            raise ValueError(f"its commit {c[:8]} is not on the host's git" if c else 'the host does not say where it starts')
        return c
    sq, mc = str(g.get('squash_commit_sha') or ''), str(g.get('merge_commit_sha') or '')
    if g.get('state') == 'merged' and (sq or mc and len(git('rev-list', '--parents', '-n', '1', have(mc)).split()) > 2):
        c = have(sq or mc)
        b = f'{c}^1'
    else:   # still open, or landed as its own commits
        b, c = str((g.get('diff_refs') or {}).get('base_sha') or ''), str(g.get('sha') or mc)
        if not b and mc and g.get('state') == 'merged':   # one parent: a squash (that commit), or a rebase (its commits keep their author times)
            if c and not _rev(repo, c):
                util.git('fetch', '-q', 'origin', c, cwd=repo)
            own = git('log', '--no-merges', '--format=%at', f'{have(mc)}..{c}').split() if _rev(repo, c) else []
            n = len(list(itertools.takewhile(own.__contains__, git('log', '--first-parent', '-n', str(len(own)), '--format=%at', mc).split()))) if own else 0
            b, c = f'{mc}~{n or 1}', mc
        c = have(c)
        b = have(b or ('' if g.get('state') == 'merged' else git('merge-base', c, head, ok=(0, 1)).strip()))
    if 'ships' not in memo:   # 129: a git before 2.38 cannot merge here, the head itself then
        memo['ships'] = (git('merge-tree', '--write-tree', '--no-messages', old, head, ok=(0, 1, 129)).split() or [head])[0] if old else head
    no = None
    try:
        why = _shape_in(git, b, c, head, old, memo)
    except ValueError as e:
        why, no = str(e), e
    if why and g.get('state') != 'merged':   # stacked on work that landed by squash: that part is not its own (never the whole branch)
        pid = lambda *a: {x.split()[0] for x in proc.git(repo, 'patch-id', '--stable', input=git(a[0], '--src-prefix=a/', '--dst-prefix=b/', *a[1:]) + '\n').out.splitlines()}
        firsts = git('rev-list', '--first-parent', '-n', '60', f'{b}..{c}').split()[1:]
        there = pid('log', '--no-merges', '-p', '-n', '300', '--format=commit %H', f'{b}..{head}') if firsts else set()
        if on := next((k for k in firsts if there and there & pid('diff', b, k)), ''):
            return _shape_in(git, on, c, head, old, memo)
    if no:
        raise no
    return why


def _shape_in(git, b, c, head, old, memo):
    """_moved_in for the MR's own span b..c: '' or what of it ships (memo['ships'])."""
    def diff(a, z):   # the same text whatever the person's git config says
        return git('diff', '--raw', '-p', '-U0', '--inter-hunk-context=0', '--src-prefix=a/', '--dst-prefix=b/', '--no-abbrev', '--no-renames', '--no-ext-diff', '--no-textconv', '--no-color',
                   '--submodule=short', '--ignore-submodules=none', a, z)

    def had(t, f):
        return collections.Counter(x.strip() for x in git('show', f'{t}:{_unquoted(f)}', ok=(0, 128)).split('\n') if x.strip())   # none: the file is not there
    puts, net, new, blobs = _side(diff(b, c))
    was = old or git('merge-base', b, head, ok=(0, 1)).strip() or b   # what is live is not known: since the head left the MR's line, never backwards
    if was not in memo:
        memo[was] = diff(was, memo['ships'])
    its, comes, added, came = _side(memo[was], {x for lines in net.values() for x in lines})
    flat = lambda hunks: {x for h in hunks for x in h}
    pairs = lambda side: {p for hunks in side.values() for h in hunks for p in zip(h, h[1:])}
    puts, new = {f: h for f, h in puts.items() if not _LOCK.search(f)} or puts, {f for f in new if not _LOCK.search(f)}   # two MRs that take one package share its lines
    mine = {x for hunks in puts.values() for x in flat(hunks)}
    if hit := sorted(blobs & came):
        return f'what ships has its file {_unquoted(hit[0][0])}'
    if (both := sorted(new & added)) and 2 * len(both) >= len(new):
        return f'what ships adds its file {_unquoted(both[0])}'
    cut = [(f, x) for f, lines in net.items() for x, n in lines.items() if n > 0]
    if not mine and cut and all(comes.get(f, {}).get(x, 0) > 0 or f in added and x not in flat(its.get(f, [])) for f, x in cut) and (
            not old or any(not (live := had(old, f)).total() or live[x] > had(c, f)[x] for f, x in cut)):   # it only takes lines out, and that is not live yet
        return f'what ships takes out its line "{cut[0][1][:60]}" too'
    same = {x: f for f in puts if f in its for x in flat(puts[f]) & flat(its[f])}
    beside = pairs(puts) & pairs(its)
    todo = sorted({*same, *(x for p in beside for x in p)}, key=lambda x: (-len(x), x))
    known, own = set(), set()

    def enough(n):
        return n and (2 * n >= len(mine) or old and (n >= 5 or 10 * n >= len(mine)))
    for i in range(0, min(len(todo), MOVED_CAP), MOVED_ASK):
        ask = todo[i:min(i + MOVED_ASK, MOVED_CAP)]
        rx = '|'.join(re.sub(r'([][\\.*+?(){}|^$])', r'\\\1', x[:80]) + ('.*' if len(x) > 80 else '') for x in ask)
        for t in dict.fromkeys(t for t in (old, b) if t):
            known |= {x.strip() for x in git('grep', '--no-line-number', '--no-column', '--no-color', '-h', '-I', '-E', '-e', f'^[[:space:]]*({rx})[[:space:]]*$', t, ok=(0, 1)).split('\n')}
        fresh = {*todo[:i + len(ask)]} - known
        own = {x for x in fresh if x in same} | {x for p in beside if fresh.issuperset(p) for x in p}
        if enough(len(own)):
            break
    if enough(len(own)):
        x = max(own, key=lambda x: (len(x), x))
        return f'what ships has {len(own)} of its {len(mine)} lines in another shape ("{x[:60]}"' + (f' in {_unquoted(same[x])})' if x in same else ')')
    if todo[MOVED_CAP:] and enough(len({*own, *todo[MOVED_CAP:], *(x for p in beside if {*p} & {*todo[MOVED_CAP:]} for x in p)})):   # those not looked up could be its change
        raise ValueError(f'{len(todo)} lines shared, more than the {MOVED_CAP} looked up, and those are older code')
    return ''


def _late_no(c, src):
    """Why a start that passed its first check may not go on: a no, an exclusion or a withdraw given while it waited; asked again right before the write."""
    env, rn, tb = c['env_name'], str(c['rc'].get('name') or ''), c.get('to') or ''
    if why := deploy_word(env, c['decision'], c.get('agent') or '', repo=rn, started=True)[1]:
        return why
    word = pin_word(env, c['decision'], rn)
    return pin_refusal(word, c.get('mrs') or [], c.get('picks'), [env])[1] or carries_left_out(word, env, c['rc'], c['repo'], src, tb, picks=bool(c.get('heads'))) or \
        unlisted(c['decision'], env, c['rc'], c.get('dep') or {}, c['repo'], src, mrs=c.get('mrs') or [])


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


def stopped_inside(repo, name, head, live=''):
    """'' or why this deploy waits: its head holds a merged MR of stopped work that is not live yet, or changes one of that MR's files (live: the commit there now).
    Files, never patches or messages: a pick, a squash or a revert hides a commit, but work that ships changes its files. What git or the host cannot show waits too."""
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
            mc, sq = str(g.get('merge_commit_sha') or ''), str(g.get('squash_commit_sha') or '')
            sha = mc or sq or str(g.get('sha') or '')   # neither: a fast-forward, the MR's head is what landed
            one = sha == sq or mc and mc != str(g.get('sha') or '') and len((out('rev-list', '--parents', '-n', '1', mc) or '').split()) > 2   # a squash or a merge commit: its first parent is the line it landed on
            base = f'{sha}^1' if sha and one else str((g.get('diff_refs') or {}).get('base_sha') or '') or (f"{mc}~{g['commits']}" if mc and g.get('commits') else '')   # a rebase merge: as many commits as the MR had
            blind.clear()
            if (live and base and there(base, sha, live) or sha and live and has(sha, live) and not (head and base and (there(base, sha, head) and undone(base, sha, live) & (files(live, head) or set()) or again(base, sha, live)))) and not blind:
                continue   # live; in its history but undone in its files: reverted there, so a head that changes them back brings it back
            blind.clear()
            hit, inside = None, bool(sha and head and has(sha, head))   # None: unknown
            if head and base:
                low = live or out('merge-base', head, base)   # nothing known to be live: all since the head left the MR's line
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
    """({n: MR}, why): every -Mrs MR of this repo is open and targets the deploy branch tb itself (a cherry-pick MR) -> the map; else ({}, '' or why this list is refused:
    only some target tb, or one was not read). Every MR is read first: the order of the list decides nothing."""
    out, other, unread = {}, [], []
    for m in mrs:
        n = re.fullmatch(r'(?:([\w.-]+))?!(\d+)', util.mr_ref(m))
        if not n or (n.group(1) and n.group(1) not in (str(rc.get('name') or ''), str(ha.get('repo') or '').split('/')[-1])):
            other.append(m)
            continue
        try:
            g = khost.invoke('mr.get', {**ha, 'n': n.group(2)}, no_memo=True)
        except Exception:   # noqa: BLE001 (any host error: its target is unknown)
            g = None
        if not g:
            unread.append(m)
        elif str(g.get('target_branch')) != tb:
            other.append(m)
        else:
            out[n.group(2)] = g
    if unread:
        return {}, f"the code host did not show {', '.join(map(str, unread))}, so its target is unknown: run it again"
    return ({}, f'-Mrs mixes MRs to {tb} with other MRs: run them separately') if out and other else (out, '')


def _cherry_src(repo, head, upstream, tb):
    """'' when each commit of head past origin/<tb> is on upstream or has an equal patch there (git cherry; a trailer proves nothing), else why."""
    if not (head and upstream):   # git reads an empty end as HEAD
        return 'its head or the source commit is unknown'
    revs = util.git('rev-list', '--reverse', f'origin/{tb}..{head}', cwd=repo).out.split()
    if not revs:
        return f'adds no commit to origin/{tb}'
    marks = {s[1]: s[0] for s in (x.split() for x in util.git('cherry', upstream, head, f'origin/{tb}', cwd=repo).out.splitlines()) if len(s) == 2}
    new = util.git('rev-list', f'{upstream}..{head}', cwd=repo)   # git cherry leaves out what is on upstream, and every merge commit
    if _ok(new):
        marks.update(dict.fromkeys(set(revs) - set(new.out.split()), '-'))
    for r in [r for r in revs if marks.get(r) != '-']:   # a diverged branch changes context lines: the -U0 patch of the trailer's source commit on upstream
        x = re.findall(r'\(cherry picked from commit ([0-9a-f]{40})\)', util.git('log', '-1', '--format=%B', r, cwd=repo).out)
        if x and _ok(util.git('merge-base', '--is-ancestor', x[-1], upstream, cwd=repo)) and _pid0(repo, r) and _pid0(repo, r) == _pid0(repo, x[-1]):
            marks[r] = '-'
    bad = [r for r in revs if marks.get(r) != '-']
    return f'its commit {bad[0][:8]} has no equal patch on {upstream} (an edited or conflict-resolved pick deploys only through a main-line MR)' if bad else ''


def _pid0(repo, c):
    """A commit's patch-id with zero context lines ('' unreadable): equal for a clean pick onto a diverged branch."""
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


# ---- list: every commit a deploy ships, shown before the person's yes to it
def _commits(repo, take, less):
    """[[sha, title, folders]] of every commit of take that less lacks: rev-list alone says which, git log only describes them."""
    span = [take, f'^{less}', '--']
    r = util.git('--no-replace-objects', 'rev-list', *span, cwd=repo)
    if not _ok(r):
        raise ValueError('git rev-list failed')
    about, shas = {}, r.out.split()
    for x in util.git('-c', 'log.showSignature=false', '-c', 'core.quotePath=off', 'log', '--format=%x00%H %s', '--name-only', '--no-renames', '--ignore-submodules=none',
                      '--diff-merges=first-parent', *span, cwd=repo).out.split('\0')[1:] if shas else []:
        head, _, files = x.partition('\n')
        dirs = sorted({'/'.join(f.strip('"').split('/')[:-1][:2]) or '.' for f in files.split('\n') if f.strip()})
        about[head[:40]] = [''.join(c if c.isprintable() else '?' for c in head[41:])[:100], ', '.join(dirs[:4]) + (f' +{len(dirs) - 4}' if len(dirs) > 4 else '')]
    return [[c, *about.get(c, ['(title not readable)', '?'])] for c in shas]


def _list_key(rc, env, tb):
    return f"{rc.get('name') or ''}>{env}>{tb}".lower()


def _shown(decision, key):
    """The row of the list a decision was given to; {} without one."""
    return (((jsonio.read_json(osp.join(paths.kit_path('decisions'), f'{decision}.json')) or {}).get('list') or {}).get('rows') or {}).get(key) or {}


def _list_row(env, rc, dep, repo, src):
    """One target's list: heads (what ships: src, a ref or a call after the fetch, and the deploy branch), new (what joins that branch), why (never checked: a CI job, a host record
    or an app build each say 'deployed' for a commit that does not run, reviews 2026-12-24)."""
    from pokey.lib.deployed import deploy_kind
    tb = '' if dep.get('tag') else str(dep.get('branch') or '')
    row = {'key': _list_key(rc, env, tb or deploy_kind(dep)), 'heads': [], 'why': 'compare by hand with what runs there', 'new': []}
    if not repo:   # the kit can never list it: a person may say yes to just that
        return {**row, 'heads': ['?'], 'why': 'the repo has no checkout here, compare by hand'}
    heads = [_rev(repo, src() if callable(src) else src), *([_rev(repo, f'origin/{tb}')] if tb else [])] if _ok(
        util.git('fetch', '-q', 'origin', '+refs/heads/*:refs/remotes/origin/*', cwd=repo)) else ['']
    if not all(heads):
        return {**row, 'why': 'the commit to deploy cannot be read (git fetch origin failed, or no such commit)'}
    cut, grafts = (util.git('rev-parse', '--is-shallow-repository', '--git-path', 'info/grafts', cwd=repo).out.split('\n') + [''])[:2]
    if cut != 'false' or osp.isfile(g := osp.join(repo, grafts)) and osp.getsize(g):   # commits past the cut exist, git just does not name them
        return {**row, 'why': 'the checkout is shallow or has info/grafts, commits would be missing here: git fetch --unshallow, or remove the grafts'}
    try:
        return {**row, 'heads': heads, 'new': _commits(repo, *heads) if tb else []}
    except Exception as e:   # noqa: BLE001 (whatever cannot be read is said, never passed over)
        return {**row, 'why': f'reading failed ({type(e).__name__})'}


def say_list(env, rows, mrs=()):
    """Print the lists [(repos[] row, checkout, list row)] and keep them in one file; its id goes on the person's yes (decide record -List)."""
    from crafty.lib import process_gates
    held = process_gates.deploy_left_out('', [env])
    for rc, repo, row in rows:
        me, tied, every, ha = str(rc.get('name') or ''), collections.defaultdict(set), row['new'], _host_ha(repo, rc)

        def read(verb, ha=ha, **kw):   # unreadable: its commits print 'MR unknown' and an MR a person left out stays out
            with contextlib.suppress(Exception):
                got = khost.invoke(verb, {**ha, **kw})
                return [g for g in (got if verb == 'mr.list' and isinstance(got, list) else [got]) if isinstance(g, dict)]
            return []
        mine = {m.split('!')[1] for m in map(util.mr_ref, mrs) if '!' in m and m.split('!')[0] in ('', me)}
        got = read('mr.list', state='merged', per_page=100) if every else []
        asked = mine | {str(x).split('!')[-1] for _, x in held if process_gates.left_repo(x) in ('', me.lower())} if every else set()
        for g in [*got, *(g for n in sorted(asked - {str(g.get('iid')) for g in got}) for g in read('mr.get', n=n))]:   # older than the host's newest 100
            for s in {str(g.get(k) or '') for k in ('merge_commit_sha', 'squash_commit_sha', 'sha')}:   # what the host ties to an exact sha: information, nothing is left out by it
                for c in [x[0] for x in every if len(s) >= 12 and x[0].startswith(s)]:
                    tied[c].add(str(g.get('iid')))
        row['mrs'] = sorted({f'{me}!{n}' for v in tied.values() for n in v})
        row['held'] = sorted({str(r.get('id')) for r, x in held for m in row['mrs'] if not process_gates.deploy_pin_covers({'not': [x]}, m)})   # marked LEFT OUT below: a yes to this list ends these answers for its MRs, none given later (process_gates.deploy_left_out)
        cli.put([f"LIST {row['key']}: would run {' + '.join(h[:8] for h in row['heads']) or '?'}\nlist not checked: {row['why']}"])
        if len(row['heads']) == 2:
            cli.put([f'known: {len(every)} commits join the deploy branch; more goes out, or away, when something else runs there than its head'])
        for c, title, dirs in every:
            no = next((str(r.get('id')) for r, x in held for n in sorted(tied[c]) if not process_gates.deploy_pin_covers({'not': [x]}, f'{me}!{n}')), '')
            cli.put([f"  {c[:8]} {title} | {', '.join(f'{me}!{n}' for n in sorted(tied[c])) or 'MR unknown'} | {dirs}" + (' | NOT NAMED' if mrs and not (tied[c] and tied[c] <= mine) else '')
                     + (f' | LEFT OUT by {no} until a yes to this list' if no else '')])
    if not all(row['heads'] for _, _, row in rows):
        cli.put(['no yes can cover this: what would ship is unknown; run it again once that is readable'])
        return
    d = {'env': env, 'rows': {row['key']: row for _, _, row in rows}}
    i = f"list-{paths.hash_text(json.dumps(d, sort_keys=True))[:12].lower()}"
    f = osp.join(paths.kit_path('deploys', create=True), f'{i}.json')
    jsonio.write_atomic(f, json.dumps({'id': i, **d}, ensure_ascii=False, indent=1))
    cli.put([f'{i} ({f}): nothing deployed. Show the person every line above; after their yes to it: decide record -Gate deploy -Item {env} -Source chat -Answer yes -List {i}'])


def unlisted(decision, env, rc, dep, repo, src, early=False, mrs=()):
    """'' when the person's yes was given to exactly this list (decide record -List), else why not, the list printed. No decision, or a plain yes on an auto target: the standing auto word covers every merge.
    early: a merge is still to be made or resumed; what it really ships is asked again right before the write."""
    if not decision:
        return ''
    row = _list_row(env, rc, dep, repo, src)
    seen, heads = _shown(decision, row['key']), row['heads']
    if early and len(heads) == 2 and proc.behind(repo, *heads) == 0:   # on the deploy branch already: this start merges nothing
        return ''
    if heads and seen.get('heads') and heads[1:] == seen['heads'][1:]:
        if heads == seen['heads'] or early and proc.behind(repo, heads[0], seen['heads'][0]) == 0:
            return ''
        up = util.git('rev-parse', f'{heads[0]}^@', f'{heads[0]}^{{tree}}', cwd=repo).out.split()   # the deploy merge itself: its parents were listed, nothing typed into it
        if up[:-1] == seen['heads'][::-1] and util.git('merge-tree', '--write-tree', '--no-messages', *up[:-1], cwd=repo).out.split() == up[-1:]:
            return ''
    if _auto_stands(decision, env, str(rc.get('name') or '')):
        cli.put([f'{env}: deploy.triggers auto covers what ships; {decision} is a yes to no list of it'])
        return ''
    say_list(env, [(rc, repo, row)], [*mrs, *(osp.isfile(osp.join(paths.kit_path('decisions'), f'{decision}.json')) and decision_pin(decision) or {}).get('mrs', [])])
    return f"{decision} is no yes to the list above ({'the list it was given to differs' if seen else 'it was given without one'}): show it to the person and ask for a yes to it"


def _auto_stands(decision, env, repo):
    """True when env would deploy now with no answer at all and this plain yes takes nothing from that: a recorded no or a later word with a pin still wins."""
    from _kit import decisions
    from bossy.lib import deploy_supervise
    rec = next((r for r in decisions.records() if str(r.get('id')) == decision), {})
    if not deploy_supervise.auto_covers(rec, env):
        return False
    wd, why = deploy_word(env, '', repo=repo)
    word = (re.match(r'WORD (\S+)', wd) or ['', ''])[1]
    return not why and (word in ('config', decision) or not pin_refusal(word, [])[0].get('pinned'))


def deploy_list(envs, repos=(), commit='', mrs=()):
    """deploy list: what a deploy of each target would ship now; read-only but for git fetch and the list file."""
    from bossy.lib.deploys import by_merge
    from pokey.lib import deployed
    for env in envs:
        rows = []
        for r, d in [(r, d) for r in config.repos() if not repos or r.get('name') in repos for d in r.get('deploys') or [] if d.get('target') == env]:
            co, src = str(r.get('checkout') or ''), commit or (lambda r=r, d=d: str(deployed._head(r, d) or ''))
            if co and not commit and by_merge(d) and (d.get('branch') or d.get('tag')):
                if isinstance(t := _target(co, env, str(d.get('branch') or ''), '', 'deploy list'), int):
                    return t
                src = f'origin/{t[2]}'
            rows.append((r, co, _list_row(env, r, d, co, src)))
        if not rows:
            cli.stop(f'deploy list: no repos[].deploys[] row with target {env}')
        say_list(env, rows, mrs)
    return 0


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
    rc, dep, from_ = t[0], t[1] or {'branch': to}, t[2]   # -To a branch no row names: its list still says what joins it
    src, pin = f'origin/{from_}', ''   # no -Commit: the source line's head (lost in the _target split)
    tb = str(dep.get('branch') or to)
    direct, direct_ha = {}, {}   # -Mrs that target the deploy branch itself (a cherry-pick MR): merged as they are, no deploy MR
    if mr and mrs and not dep.get('tag') and tb != from_:
        direct_ha = _host_ha(repo, rc)
        direct, mixed = _direct_mrs(direct_ha, rc, mrs, tb)
        if mixed:
            print(f'REFUSED deploy merge: {mixed}; nothing merged')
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
    if decision and len(direct) > 1:   # each merge moves the branch the next one's list was made on
        print(f'REFUSED deploy merge: one MR to {tb} per deploy, each on a yes to its own list; nothing merged')
        return 1
    for s in [str(g.get('sha')) for g in direct.values()] or [src]:
        if why := carries_left_out(pinned_by, str(dep.get('target') or to), rc, repo, s, '' if dep.get('tag') or tb == from_ else tb, from_, bool(direct)) or (
                unlisted(decision, str(dep.get('target') or to), rc, dep, repo, s, not dep.get('tag'), mrs) if dep.get('tag') or tb != from_ else ''):   # a trunk: nothing to merge
            print(f'REFUSED deploy merge: {why}; nothing merged')
            return 1
    # the word is used here, at the first merge, never at opsy's pre-check; its env's later targets and resumes (any run id) pass until deploy record
    w_env = str(dep.get('target') or to)
    if why := deploy_word(w_env, decision, agent if decision else '', use=bool(decision), repo=str(rc.get('name') or ''))[1]:   # no id: a spent word never outranks a recorded no
        print(f'REFUSED deploy merge -To {w_env}: {why}; nothing merged')
        return 1
    if direct:
        dmm, dmm_text = _dmm(dep)
        c = dict(repo=repo, env_name=w_env, decision=decision, agent=agent, rc=rc, dep=dep, ha=direct_ha, to=tb, from_=from_, dmm=dmm, dmm_text=dmm_text,
                 wait_minutes=wait_minutes, mrs=mrs, picks=picks, heads={n: str(g.get('sha')) for n, g in direct.items()})
        for n, g in direct.items():   # the first failure stops: no later MR lands on a half-applied branch
            if _merge_on_green(c, n, g.get('web_url') or khost.invoke('mr.url', {**direct_ha, 'n': n}), None, ''):
                return 1
        return 0
    if dep.get('tag'):
        return _tag(repo, dep, from_, src, to, push, dict(repo=repo, rc=rc, dep=dep, env_name=w_env, to='', decision=decision, agent=agent, mrs=mrs, picks=picks, ha={}))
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
            listed = khost.invoke('mr.list', {**ha, 'state': 'opened', 'target_branch': to, 'per_page': 50}, no_memo=True)
            if listed is None:
                raise RuntimeError(khost.LAST_ERROR or 'no answer')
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
        why = _late_no(c, f'refs/tags/{tag}')   # the fetch above may have moved src
        print(f'REFUSED deploy merge: {why}; do not push {tag}' if why else f'tagged {tag}: git -C {repo} push origin {tag}')
        return 1 if why else 0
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
        _mark(wt, f"merging {os.getpid()} {util.git('rev-parse', 'HEAD', cwd=wt).out.strip()}")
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
            if known and _ok(util.git('checkout', '--theirs', '--', f, cwd=wt)) and _ok(util.git('add', '--', f, cwd=wt)):
                now, want = (util.git('rev-parse', x, cwd=wt) for x in (f':{f}', f'{src}:{f}'))
                known = _ok(now) and _ok(want) and now.out.strip() == want.out.strip()   # what is staged, not what the calls say
                if not known:
                    util.git('checkout', '-m', '--', f, cwd=wt)   # its conflict back: `git add` had marked it solved
            else:
                known = False
            if known:
                print(f'auto: {f} (deploy copy = an older {from_} version -> took {from_})')
            else:
                left.append(f)
        if left:
            _mark(wt, '')
            print('UNRESOLVED (deploy branch has its own changes): ')
            util.emit([f'  {f}' for f in left])
            print(f'Resolve in {wt} (a devy or a person: git add, crafty.py wt commit -Dir {wt} -NoStage; no push), then hand it back: the same deploy merge command again resumes this worktree, pushes {br} and opens the deploy MR; never push to {to}.')
            return 1
        msg = commit_message(c['dep'], from_, to, c['env_name'], conf)
        r = util.kit_cmd('dev', commit_args(wt, msg, c['prose_ok']))
        util.emit(r.out.splitlines())
        if not _ok(r):
            _mark(wt, '')   # a person finishes it
            print(f'commit FAILED (hooks?) in {wt}')
            return 1
        _mark(wt, f"made {util.git('rev-parse', 'HEAD', cwd=wt).out.strip()}")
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
    to, ha, dmm, rc = c['to'], c['ha'], c['dmm'], c['rc']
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
        return _after_merge(c, url, cur, ahead, [])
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
    was = (_shown(c['decision'], _list_key(rc, c['env_name'], to)).get('heads') or [])[1:]   # the merge call pins the MR's head only: the deploy branch is asked last
    if was and util.git('ls-remote', '--heads', 'origin', f'refs/heads/{to}', cwd=c['repo']).out.split()[:1] != was:
        print(f'REFUSED deploy merge: {to} is no longer at the {was[0][:8]} of the list, or cannot be read: run it again; {url} not merged')
        return 1
    t0 = time.time()
    failed, down = khost.fails(), khost._downs()
    done = khost.invoke('mr.merge', {**ha, 'n': iid, 'method': dmm, 'sha': cur.get('sha'), 'deployMr': True}) or {}
    err = str(khost.LAST_ERROR)
    if not done and khost.fails() > failed and khost._downs() == down and not net.transient(err):   # the host answered no: asking 30 more times changes nothing
        done = khost.invoke('mr.get', {**ha, 'n': iid}, no_memo=True) or {}   # once: a call can fail after the merge landed
        if done.get('state') != 'merged':
            print(f"deploy MR {url} merge REFUSED by the host: {err}; merge it by hand ({c['dmm_text']})")
            return 1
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
    if done.get('state') != 'merged' and khost._downs() > down:
        print(f"deploy MR {url} merge UNKNOWN: the host did not answer ({khost.LAST_ERROR or err}); it may have merged: run the same command again")
        return 1
    if done.get('state') != 'merged':
        print(f"deploy MR {url} merge FAILED (state {done.get('state')}): merge it by hand ({c['dmm_text']})")
        return 1
    return _after_merge(c, url, {**cur, **done, 'sha': cur.get('sha')}, ahead, was)


def _after_merge(c, url, done, ahead, was):
    """Everything after a merge, also of one found merged already (was: the branch head the list was checked against, [] unknown)."""
    to, from_, dmm, rc = c['to'], c['from_'], c['dmm'], c['rc']
    no_ci = ((rc.get('ci') or {}).get('mrPipelines')) is False
    msha = str(done.get('merge_commit_sha') or done.get('squash_commit_sha') or '')
    print(f"merged deploy MR {url} into {to} (merge commit{' ' + msha[:8] if msha else ''}{f', {ahead} commits from {from_}' if ahead else ''})")
    alone = was and _ok(util.git('fetch', '-q', 'origin', to, cwd=c['repo']))
    if alone and dmm == 'rebase':   # which commits it leaves differs per host: the files must be those of the listed head plus the MR
        got, want = (util.git(*x, cwd=c['repo']).out.split() for x in (('rev-parse', f'origin/{to}^{{tree}}'), ('merge-tree', '--write-tree', '--no-messages', was[0], str(done.get('sha')))))
        alone = got and got == want
    elif alone:
        alone = msha and _rev(c['repo'], f'{msha}^1') == was[0]
    if was and not alone:
        print(f'NOT IN THE LIST: {to} moved during the merge (or cannot be read): tell the person now what went out too: git log {was[0][:8]}..origin/{to}')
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


def _shows(ha, iid, head):
    """The code host shows head as this MR's commit, asked again for a short while after a push."""
    for i in range(10):
        time.sleep(util.fparam('deploy.mergePollSec') if i else 0)
        if str((khost.invoke('mr.get', {**ha, 'n': iid}, no_memo=True) or {}).get('sha') or '') == head:
            return True
    return False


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
    rc, dep, from_ = t[0], t[1] or {'branch': to}, t[2]   # -To a branch no row names: its list still says what joins it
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
        at = util.git('log', '-1', '--format=%cI', c, cwd=repo).out.strip()   # the source's time: the same pick again is the same commit, the one the person's list showed
        head = proc.run_exe('git', ['-C', repo, 'commit-tree', tree, '-p', head, '-m', msg], env={**os.environ, 'GIT_AUTHOR_DATE': at, 'GIT_COMMITTER_DATE': at}).out.strip()
        if not head:
            print(f'REFUSED deploy pick: commit-tree of {c[:8]} failed; nothing pushed')
            return 1
    why = _cherry_src(repo, head, f'origin/{from_}', tb)
    if why:
        print(f'REFUSED deploy pick: the pick {why}; nothing pushed')
        return 1
    if why := carries_left_out(pin_word(env_name, decision, str(rc.get('name') or '')), env_name, rc, repo, head, tb, from_, True) or unlisted(decision, env_name, rc, dep, repo, head, mrs=refs):
        print(f'REFUSED deploy pick -To {env_name}: {why}; nothing pushed')
        return 1
    bp = str(dep.get('branchPrefix') or config.setting('deploy.branchPrefix', 'deploy/'))
    br, dmm = f"{bp}{_env_slug(rc, env_name, tb)}-pick-{'-'.join(iids)}", _dmm(dep)[0]
    try:
        listed = khost.invoke('mr.list', {**ha, 'state': 'opened', 'target_branch': tb, 'per_page': 50}, no_memo=True)
        if listed is None:
            raise RuntimeError(khost.LAST_ERROR or 'no answer')
        open_ = [x for x in listed if x and str(x.get('source_branch')) == br]
    except Exception as e:   # noqa: BLE001 (any host failure: nothing done)
        print(f'deploy pick: open MRs unreadable ({e}): nothing pushed, run it again')
        return 1
    if why := _row(dict(repo=repo, rc=rc, env_name=env_name, to=tb, decision=decision, ha=ha), [str(x.get('iid')) for x in open_[:1]]):
        print(f'REFUSED deploy pick -To {env_name}: {why}; nothing pushed')
        return 1
    if open_:
        iid = str(open_[0].get('iid'))
        print(f'pick MR: !{iid} ({br} -> {tb}; resumed: open from an earlier run)')
    old = (util.git('ls-remote', '--heads', 'origin', f'refs/heads/{br}', cwd=repo).out.split() or [''])[0]
    if old and old != head:   # only the kit's own older pick is replaced, never a commit typed on its branch
        got = _ok(util.git('fetch', '-q', 'origin', f'refs/heads/{br}', cwd=repo)) and _rev(repo, old)
        own = lambda r: (re.findall(r'\(cherry picked from commit ([0-9a-f]{40})\)', util.git('log', '-1', '--format=%B', r, cwd=repo).out) or [''])[-1] in picks
        if not got or not _ok(util.git('merge-base', '--is-ancestor', old, f'origin/{tb}', cwd=repo)) and (why := _cherry_src(repo, old, f'origin/{from_}', tb) or next(
                (f'its commit {r[:8]} is no pick of these MRs' for r in util.git('rev-list', f'origin/{tb}..{old}', cwd=repo).out.split() if not own(r)), '')):
            print(f"REFUSED deploy pick: {br} on origin holds other work ({why if got else 'its head cannot be read'}): move it to another branch; nothing pushed")
            return 1
    if old != head and not _ok(util.git('push', '-q', f'--force-with-lease=refs/heads/{br}:{old}', 'origin', f'{head}:refs/heads/{br}', cwd=repo)):
        print(f"push of {br} FAILED: {f'!{iid} still holds its older pick' if open_ else 'no pick MR'}")
        return 1
    if open_ and old != head:   # {tb} moved while the MR was open: the MR takes this pick, the one the person's list showed
        print(f'pick MR: !{iid} now holds the pick on the current {tb} ({head[:8]}, before {old[:8]})')
        if not _shows(ha, iid, head):
            print(f'deploy pick: the code host does not show {head[:8]} on !{iid} yet; not merged: run it again')
            return 1
    if not open_:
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
    if not p:
        return ''
    if util.git('status', '--porcelain', cwd=p).out.strip() and not (_cut(p) and _keep_cut(p)):
        return ''
    return p if util.git('rev-list', '--count', f'origin/{to}..HEAD', cwd=p).out.strip() == '0' or _pushed(p, br) or _no_typing(p) else ''


def _pushed(p, br):
    """Every commit of HEAD is on origin/<br> (an earlier merge's push, e.g. squash-merged): a reset loses nothing."""
    if not _ok(util.git('fetch', '-q', 'origin', br, cwd=p)):
        return False
    return util.git('rev-list', '--count', f'origin/{br}..HEAD', cwd=p).out.strip() == '0'


def _mark(p, text=None):
    """The kit's note in a merge worktree's own git folder: 'merging <pid> <head>' while it merges, 'made <sha>' once it committed.
    text None reads it, '' drops it (the merge is a person's to finish)."""
    f = util.git('rev-parse', '--git-path', 'kit-automerge', cwd=p).out.strip()
    if not f:
        return ''
    f = osp.join(p, f)
    if text:
        with open(f, 'w', encoding='utf-8') as fh:
            fh.write(text)
    elif text == '':
        with contextlib.suppress(FileNotFoundError):
            os.remove(f)
    elif osp.isfile(f):
        with open(f, encoding='utf-8') as fh:
            return fh.read()
    return ''


def _cut(p):
    """A run of the kit ended in the middle of its merge: nothing committed, its process gone (this one: its earlier call ended)."""
    w = _mark(p).split()
    if len(w) != 3 or w[0] != 'merging' or not w[1].isdigit() or int(w[1]) != os.getpid() and proc.pid_alive(int(w[1])):
        return False
    return util.git('rev-parse', 'HEAD', cwd=p).out.strip() == w[2]


def _keep_cut(p):
    """The files a cut merge left (somebody may have solved a conflict there since) kept under refs/kit/cut-<tree> before the reset -> the ref, '' = not kept."""
    ok = _ok(util.git('add', '-A', cwd=p))
    tree = util.git('write-tree', cwd=p).out.strip() if ok else ''
    c = util.git('commit-tree', tree, '-p', 'HEAD', '-m', 'wip: files of a cut deploy merge', cwd=p) if tree else None
    ref = f'refs/kit/cut-{tree[:12]}'
    if not c or not _ok(c) or not _ok(util.git('update-ref', ref, c.out.strip(), cwd=p)):
        print(f'cut merge in {p}: its files could not be kept, nothing reset: commit or remove them')
        return ''
    print(f'cut merge in {p}: its files are kept in {ref} (git checkout {ref} -- <file>)')
    return ref


def _no_typing(p):
    """Every commit of HEAD that no remote branch has is the kit's own, nothing a person typed: the one it noted (its own conflict
    choices), else a merge git makes again from its two parents without a conflict."""
    own = util.git('rev-list', '--parents', 'HEAD', '--not', '--remotes', cwd=p)
    rows = [x.split() for x in own.out.splitlines() if x.strip()]
    if not _ok(own) or not rows or any(len(r) != 3 for r in rows):
        return False
    noted = _mark(p).split()
    for c, a, b in rows:
        if noted == ['made', c]:
            continue
        made, has = util.git('merge-tree', '--write-tree', '--no-messages', a, b, cwd=p), util.git('rev-parse', f'{c}^{{tree}}', cwd=p)
        if not _ok(made) or not _ok(has) or made.out.strip() != has.out.strip():
            return False
    return True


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
        if _pushed(p, br) or _no_typing(p):   # an earlier pushed merge or the kit's own one, not a person's resolution: deploy_reusable resets it
            return ''
        why = f'origin/{to} (it moved: merge it in there)' if not has_to else f'{src} (the source moved: re-run with -Commit <the source commit it merged>)'
        return f'REFUSED deploy merge: {p} ({br}) holds {own} resolved commit(s) without {why}, or remove the worktree to start over; nothing merged'
    marks = lambda base: [x for x in util.git('diff', '--check', base, 'HEAD', cwd=p).out.splitlines() if 'leftover conflict marker' in x]
    theirs = marks(src)
    if bad := [x for x in marks(f'origin/{to}') if x in theirs]:   # in neither side: the resolution left it
        return f"REFUSED deploy merge: conflict marks left in {p} ({br}): {'; '.join(bad[:5])}: fix and commit them (crafty.py wt commit -Dir {p}); nothing merged"
    return p
