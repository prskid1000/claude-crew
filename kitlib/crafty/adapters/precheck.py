# Usage: loaded by devtools.py from adapters/ (a plugin); its verb: python -X utf8 devtools.py precheck <task> [--mr <repo>!<iid>|<iid> ...] [--dir <wt>] [--spec <mr.json>] [--scope '<glob>,..'] [--scope-ok <id>] [--kind dev-env] [--json] | --staged --dir <wt> | selftest. Exit codes: 0 ok · 1 problems · 2 usage.
"""Precheck plugin: the mechanical rules review findings repeat (kitty-precheck mined 1848 revy findings, 2026-11-25), run by devy
before it asks for review (crafty ship.md) so revy reads logic. Each problem prints `PRECHECK <ref> <CODE>: <problem> -> <fix>`.
MRs: --mr refs, else the task's tracked MRs (another task's branch: skipped), else the open MR of --dir's branch (or --spec rendered: before the MR opens).
Git (diff, commits, line endings, scope, loop head): --dir, else the repos[] checkout of each MR's repo (origin fetched).
Rules: TITLE (mrTitleFormat / keyed form, task id) · SECTIONS (the MR spec sections, empty, order) · PROSE (mr-title, mr-body; footer,
doc lines, Tags, Follow-ups uncounted) · HOW-TESTED (table, Not run / Pure logic line, a mark against its verdict, a failed head pipeline, an open MR with no file change) · UI (UI files
changed: a UI line, never "not a UI change") · DOCS (each required process doc linked by URL) · TRACKER (task link) · LINKS (every
Links bullet naming an MR / PR has its URL or ref) · COMMITS (commit prose: commitStyle subject, a repo's repos[].commitStyle instead, caps; no wip subject; the head
carries repos[].commitMarker) · EOL (a file
whose diff is mostly line endings) · SCOPE (files outside the area globs) · LOOP (a local loop PASS whose head is the MR head, or only
docs changed since) · PROOF (devtools.py proof <task> gaps) · BEHIND (a conflict with the target; policy default off) ·
ID-COMMENT (added comments, log messages, changelog lines matching mr.commentIds; unset: none) · BODY-LINES (each mr.requiredLines regex
has a body line; unset: none) · SECRET (gitleaks, else key patterns) · LINT (lint_changed.py on changed lines + typecheck); a check in
repos[].ownChecks (the repo's own commit hook) is skipped. --staged: SECRET + ID-COMMENT on the staged diff (wt commit). devtools.py
finish runs SECRET, ID-COMMENT, LINT on its loop checkpoint's worktree (its loop head when the worktree moved on); devtools.py merge refuses BODY-LINES.
--kind dev-env (crafty ship.md "Dev-env change"; also read from the task's track record, onMerged closed): DOCS and PROOF off, DEFAULTS
on (a removed line of a code / config file with a string, number, flag or name its hunk's added code no longer holds = a changed
default: no dev-env change; a heuristic that fails closed: a rename or a refactor is flagged too).
Dev-env change, the steps (a new key or an env override whose unset path is today's value; instead of finish, plain track add, deploy request):
  crafty.py tracker create -Spec <json> (kind Chore); crafty.py tracker tags <task> kind=chore flow=dev-env
  crafty.py checkpoint -Agent <id> -Run <run> -Step loop -Item <task> -Dir <wt> -Evidence "round 1 PASS: <the env run that used it>"
  devtools.py mr <wt> --spec mr.json; bossy.py track add -Task <task> -Mrs <repo>!<iid> -OnMerged closed   (closed once merged, never promoted)
  crafty.py tracker status <task> review
  devtools.py precheck <task> --dir <wt> --kind dev-env
  devtools.py merge <wt> <iid> --no-docs 'dev-env <what>'   (runs DEFAULTS again: a changed default = NOT_MERGED, no override)
Sections: L40-371 rules · L374-585 diff checks · L588-909 context · L912-986 verb · L989-1194 selftest · L1197-1332 areas"""
import contextlib, io, json, os, re, subprocess, sys, time

from _kit.os_ import PROSE_UNRUN, prose_unrun
from _kit.fmt import KEYS

DT = None
PHASES = {}   # phase -> seconds this run: the timing line + calls log precheck-timing (tidy-17: 4-8 min runs named no phase)
WIP =re.compile(r'(?i)^(wip|chore\(wip\))[:(]|released with uncommitted work')
BAD_MARK = re.compile(r'(❌|✗|:x:)\s*\**\s*PASS\b|(✅|✔|:white_check_mark:)\s*\**\s*FAIL\b')
DOC_ONLY = re.compile(r'(?i)\.(md|txt|rst|adoc)$')


# ---- rules: each (ctx) -> [(code, problem, fix)]; ctx holds the texts and git facts, no I/O here
def title_rx(fmt, task, tag, key='', known=()):
    """mrTitleFormat as a regex: {type} a word, {task} the task id, {tag} tracker.branchTag; as devtools_render.py fmt_line drops an empty
    placeholder with its ' -' or '()', every one but type / change / task / key is optional."""
    if key and '{key}' not in fmt:   # devtools_render.py render_title: a keyed task's naming form
        return re.compile(r'^[a-z]+(\([^)]*\))?!?:\s*\S.*\[' + re.escape(key) + r'\]$')
    val = {'type': r'[a-z]+!?', 'task': re.escape(task) if task else r'\S+', 'tag': re.escape(tag), 'key': re.escape(key) if key else r'\S+'}
    need, lit = {'type', 'change', 'task', 'key', *known}, lambda s: re.sub(r'\\ ', r'\\s*', re.escape(s))
    fill = lambda s: re.sub(r'\{(\w+)\}', lambda m: val.get(m.group(1), r'.+?'), lit(s).replace(r'\{', '{').replace(r'\}', '}'))
    out, pos = '', 0
    for m in re.finditer(r'\s*-\s*\{(\w+)\}|\(([^()]*\{\w+\}[^()]*)\)|\{(\w+)\}', fmt):
        names = set(re.findall(r'\{(\w+)\}', m.group(0)))
        piece = r'\s*-\s*' + val.get(m.group(1), r'.+?') if m.group(1) else r'\s*\(' + fill(m.group(2)) + r'\)' if m.group(2) is not None else val.get(m.group(3), r'.+?')
        out += lit(fmt[pos:m.start()]) + (f'(?:{piece})' if names & need else f'(?:{piece})?')
        pos = m.end()
    return re.compile('^' + out + lit(fmt[pos:]) + '$')


def r_title(c):
    """TITLE: the title matches mrTitleFormat, else the keyed naming form, else the mr-title format render_title uses."""
    blk = ((DT.plugin('docs').doc_def('mr-title') or {}).get('blocks') or [{}])[0]   # {{if:..}} / {{join:..}} stay literal: such a format fails TITLE
    fmt = c.get('titleFormat') or re.sub(r'\{\{\s*(\w+)\s*\}\}', r'{\1}', str(blk.get('text') or '{{type}}({{scope}}): {{change}} ({{task}})'))
    key = (c.get('key') or '') if not c.get('titleFormat') or '{key}' in fmt else ''   # a set mrTitleFormat wins over the naming form (devtools_render.py render_title)
    if title_rx(fmt, c.get('task') or '', c.get('tag') or '', key, ['repo'] if c.get('repo') else []).match(re.sub(r'(?i)^(draft|wip)\s*:\s*', '', (c.get('title') or '').strip())):   # a Draft MR (mr spec draft)
        return []
    want = f"<type>(<scope>): <change> [{key}]" if key and '{key}' not in fmt else fmt
    return [('TITLE', f'title "{c.get("title")}" does not follow {want}', 'devtools.py render mr-title mr.json, then devtools.py mr --spec mr.json')]


def title_gap(worktree, title):
    """mr --check: the TITLE rule before the push ('' = it passes, no task on the branch, or TITLE does not block)."""
    if not os.path.isdir(worktree) or _mode('steps.dev.precheck.TITLE', tree=worktree) != 'block':
        return ''
    tid = DT.task_of_branch(DT._run(['git', '-C', worktree, 'rev-parse', '--abbrev-ref', 'HEAD']))
    if not tid:
        return ''
    fmt = DT.CFG.get('mrTitleFormat') or ''
    c = {'task': tid, 'title': title, 'titleFormat': fmt, 'tag': DT.TAG if DT.is_task_id(tid) else '', 'key': DT.task_key(tid),
         'repo': DT.remote(worktree)[1] if '{repo}' in fmt else ''}
    return '; '.join(f'{problem} ({fix})' for _, problem, fix in r_title(c))


def counted(body, footer, doc_rx):
    """The body as devtools.py mr counted it: no footer, doc link lines, Tags line Follow-ups or Notes section (added after the gate)."""
    b = re.sub(r'(?ms)^## (?:Follow-ups|Notes)[ \t]*\n.*?(?=^## |\Z)', '', body.replace('\r\n', '\n'))
    b = b.replace(footer, '') if footer else b
    return '\n'.join(ln for ln in b.split('\n') if not ln.startswith('Tags: ') and not any(r.match(ln) for r in doc_rx))


def r_sections(c):
    """SECTIONS: every MR spec section heading (c['sections']) is in the body; the spec's empty / order gaps (sectionGaps)."""
    body, out = c.get('body') or '', []
    miss = [h for h in c.get('sections') or [] if not re.search(r'(?m)^' + re.escape(h) + r'\s*$', body)]
    if miss:
        out.append(('SECTIONS', f'body is missing {", ".join(miss)}', 'templates.md "MR spec": render the body from mr.json'))
    out += [('SECTIONS', g, 'fill it, or n/a — <why>') for g in c.get('sectionGaps') or [] if not g.startswith('missing sections')]
    return out


def r_prose(c):
    return [('PROSE', f'{k}: {f}', 'nothing was judged: run it again' if prose_unrun([f]) else f'rewrite (same facts) under templates.md "Writing standards" {k}')
            for k, fs in (c.get('prose') or {}).items() for f in fs]


def r_how_tested(c):
    """HOW-TESTED: a "## How tested" section is a table with a "Not run:" / "Pure logic:" line; no mark contradicts its verdict."""
    body, out = c.get('body') or '', []
    m = re.search(r'(?ms)^## How tested[^\n]*\n(.*?)(?=^## |\Z)', body)
    if not m:
        return out
    if not re.match(r'\s*\|', m.group(1)):
        out.append(('HOW-TESTED', '"## How tested" is not a table', 'use "| Check | Result |" rows'))
    if not re.search(r'(?im)^\s*[-*|]?\s*(\*\*)?(not run|pure logic)(\*\*)?\s*[:|]', m.group(1)):
        out.append(('HOW-TESTED', '"## How tested" has no "Not run:" or "Pure logic:" line', 'add "Not run: <what, why>" (or "Not run: nothing")'))
    for bad in BAD_MARK.finditer(body):
        out.append(('HOW-TESTED', f'"{bad.group(0)}": the mark contradicts its verdict', 'one mark per result (PASS ✅, FAIL ❌)'))
    return out


def r_ui(c):
    """Require UI verification matrix/screenshot proof when UI files changed."""
    ui = c.get('uiFiles') or []
    if not ui:
        return []
    line = re.search(r'(?im)^\s*[-*|]?\s*(\*\*)?UI(\*\*)?\s*[:|]\s*(.*)$', c.get('body') or '')
    if not line:
        return [('UI', f'UI files changed ({", ".join(ui[:3])}) and the body has no "UI:" line', '"UI: <committed spec or screenshot link>"')]
    said = line.group(3).strip().strip('*|` ')
    if re.search(r'(?i)not a UI change', said):
        return [('UI', f'"UI: not a UI change" but UI files changed ({", ".join(ui[:3])})', '"UI: <committed spec or screenshot link>"')]
    link = re.search(r'https?://|\]\(', said)
    proof = link or re.search(r'[\w.-]+[/\\][\w.-]+|[\w-]+\.[A-Za-z]\w{1,7}\b', said)
    if not proof or not link and re.match(r'(?i)(none|pending|todo|tbd|n/?a)(?![\w./-])', said):
        return [('UI', f'UI files changed ({", ".join(ui[:3])}) and the "UI:" line names no proof: "{said[:40]}"', '"UI: <committed spec or screenshot link>"')]
    return []


def r_docs(c):
    """DOCS: the body has a "<label>: <url>" line for each doc the task needs (c['docs'])."""
    out = []
    for d in c.get('docs') or []:
        if not d['rx'].search(c.get('body') or ''):
            fix = 'devtools.py mr --spec mr.json again (adds its published line)' if d.get('url') else 'devtools.py finish <task> cases review --ai cases'
            out.append(('DOCS', f'no "{d["label"]}: <url>" line{" (published: " + d["url"] + ")" if d.get("url") else ""}', fix))
    return out


def r_tracker(c):
    link = c.get('taskLink') or ''
    return [('TRACKER', f'body has no tracker task link ({link})', 'the task URL in "## Summary" or "## Links"')] if link and link not in (c.get('body') or '') else []


def r_links(c):
    """Verify MR ## Links section contains required tracker/reference links."""
    m = re.search(r'(?ms)^## Links[^\n]*\n(.*?)(?=^## |\Z)', c.get('body') or '')
    bad = [ln.strip() for ln in (m.group(1) if m else '').split('\n') if re.match(r'\s*[-*]', ln) and re.search(r'\b(MR|PR|merge request|pull request)\b', ln)
           and not re.search(r'https?://|[\w./-]+!\d+|#\d+', ln)]
    return [('LINKS', f'"{b[:80]}" names an MR with no URL', 'the full MR URL ([repo!n](<url>))') for b in bad]


def r_commits(c):
    """Check commit message style and WIP/fixup hygiene on branch commits."""
    out = [('COMMITS', f'not checked: {c["gitErr"]}', 'run it again')] if c.get('gitErr') else []
    for sha, msg, found in c.get('commits') or []:
        subj = msg.split('\n', 1)[0]
        if WIP.search(subj):
            out.append(('COMMITS', f'{sha[:10]} "{subj[:60]}" is a WIP commit', 'squash it into a real commit (crafty.py wt commit), push'))
        out += [('COMMITS', f'{sha[:10]}: {f}', 'nothing was judged: run it again' if prose_unrun([f]) else 'reword it (amend the head, push --force-with-lease: your own branch only)') for f in found]
    if c.get('marker') and c.get('headMsg') and c['marker'] not in c['headMsg']:   # CI fails a head the repo's commit hook did not mark
        out.append(('COMMITS', f'the head commit lacks repos[].commitMarker "{c["marker"]}" (its commit hook did not run)',
                    'fix the hook setup (core.hooksPath, its deps), git commit --amend --no-edit (the hook runs again; never type the marker), push --force-with-lease'))
    return out


CONV = 'required fact missing: conv'


def repo_style(commits, style, kit=False):
    """repos[].commitStyle (the repo's own commitlint rule) replaces the kit-wide subject rule (commitStyle) for that repo;
    without one, a subject in commitFormat passes it (a kit tree stays Conventional)."""
    if not style and kit:
        return commits
    if not style:
        from crafty.lib.process_gates import format_subject
        return [(s, m, [x for x in f if x != CONV] if CONV in f and format_subject(m.split('\n', 1)[0].rstrip()) else f) for s, m, f in commits]
    try:
        ok = re.compile(DT.py_rx(style) if DT else style, re.I).search   # parity: wt commit's match ignores case
    except re.error:
        return [(s, m, f + [f'repos[].commitStyle {style!r} is no valid regex']) for s, m, f in commits]
    return [(s, m, [x for x in f if x != CONV] + ([] if ok(m.split('\n', 1)[0]) else [f'subject misses repos[].commitStyle {style!r}'])) for s, m, f in commits]


def r_eol(c):
    return [('EOL', f'{p}: {raw} changed lines, {real} without line-ending changes', 'restore its line endings (.gitattributes / the file\'s own CRLF or LF)')
            for p, raw, real in c.get('eol') or [] if raw >= 20 and real * 2 < raw]


def r_empty(c):
    """HOW-TESTED: an open MR whose head adds no file over its target (a branch reset to main) still reads as a tested fix."""
    return [('HOW-TESTED', f'no file changes between {c.get("base") or "the target"} and head {str(c.get("head") or "")[:8]}: nothing the MR claims is in it',
             'push the fix commits, or close the MR')] if c.get('emptyDiff') and c.get('state') not in ('merged', 'closed') else []


def r_scope(c):
    out = c.get('outside') or []
    if c.get('gitErr') and c.get('globs'):
        return [('SCOPE', f'not checked: {c["gitErr"]}', 'run it again')]
    return [('SCOPE', f'{len(out)} file(s) outside the area {c.get("globs")}: {", ".join(out[:5])}', 'revert them, or a decide record -Gate scope id (devtools.py mr --scope-ok)')] if out else []


def r_loop(c):
    """Check that dev-loop review completed for the latest MR HEAD commit."""
    ok, head, mr_head, since = c.get('loopOk'), c.get('loopHead') or '', c.get('head') or '', c.get('sinceLoop')
    if not c.get('task'):   # no task branch: no loop to find
        return []
    redo = 'run the loop, then crafty.py checkpoint -Step loop -Item <task> -Dir <wt> -Evidence "round <n> PASS"'
    if ok is None:
        return [('LOOP', 'no local loop checkpoint for this task', redo)]
    if not ok:
        return [('LOOP', f'the last local loop is not PASS ({c.get("loopEv", "")[:100]})', 'fix and ' + redo)]
    from crafty.lib.checkpoint import owner_passed
    if owner_passed(c.get('loopEv')):   # any head
        return []
    if c.get('gitErr'):
        return [('LOOP', f'not checked: {c["gitErr"]}: the changes since the loop are unknown', 'run it again')]
    if not head and mr_head and c.get('codeFiles'):
        return [('LOOP', 'the loop PASS checkpoint has no head (written without -Dir): its code state is unknown', redo)]
    if head and mr_head and not mr_head.startswith(head[:7]) and not head.startswith(mr_head[:7]) and since:
        return [('LOOP', f'local loop PASS at {head[:10]}, MR head {mr_head[:10]} changed {", ".join(since[:3])}', 'rerun the loop on this head, checkpoint it')]
    return []


def r_proof(c):
    return [('PROOF', g, 'testing.md "Proof": close the gap (devtools.py cases result)') for g in c.get('proofGaps') or []]


TEST_FILE = re.compile(r'(?i)(^|/)(tests?|specs?|__tests__|e2e|cypress|fixtures?)/|[._-](test|spec)s?\.\w+$|(^|/)test_[^/]+$|Tests?\.\w+$')
TOKEN = re.compile(r""""((?:[^"\\]|\\.)+)"|'((?:[^'\\]|\\.)+)'|((?<![\w.)\]])-?\d[\w.]*)|([A-Za-z_][\w.]*)""")   # string, number (sign, 8.0.42, 30s), word
COMMENT = re.compile(r'^\s*(#(?!define|include)|//|/?\*|--(?=\s|$)|<!--|;|$)')
FLAG = re.compile(r'(?i)^(true|false|yes|no|on|off|null|none|nil)$')
TAIL = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|(?:^|(?<=\s))(?:#|//)(?=\s|$).*$""")   # a removed line: only a sure trailing comment goes
TAIL_NEW = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|/\*.*?\*/|<!--.*?-->|(?<=\s)(?:#|//|--\s|;\s).*$""")   # an added line: all that may be one


def code_of(ln, added=False):
    """A line without its trailing comment ('' = a comment or blank line): a value kept only in a comment is not kept."""
    return '' if COMMENT.match(ln) else (TAIL_NEW if added else TAIL).sub(lambda m: m.group(0) if m.group(0)[:1] in '"\'' else '', ln).rstrip()


def default_changes(diff):
    """[(file, old line, lost tokens)], at most 5, of a `git diff -U0` (diff_u0): a removed line of a code / config file (no test,
    no doc, no comment) with a token the added code no longer holds. A number (its sign, 8.0.42, 30s), a flag word and a plain name
    stay in their hunk; a string literal stays whole in its file; a dotted name keeps its object in the hunk and its members in the
    file (a call moved into a helper); a line moved whole within its file is kept. `X = "a"` -> `X = env("X") or "a"` keeps every
    token; `X = "b"`, 30 -> 60, true -> false, a dropped or commented-out line, a replaced binary and a file whose name the header
    hides are changed defaults. Limits (revy reads the diff): token presence, not order or operators (30 -> 30 * 2, two values
    swapped in one hunk pass); a rename or a refactor is flagged too."""
    files, f, hunk = [], None, None
    for ln in diff.replace('\r\n', '\n').split('\n'):
        if ln.startswith('diff --git '):
            f = {'name': '', 'hunks': [], 'binary': False}
            files.append(f)
            hunk = None
        elif f is None:
            continue
        elif hunk is None and ln[:6] in ('--- a/', '+++ b/'):   # a deleted file keeps its a/ name (+++ /dev/null); a path with a space ends in a tab
            f['name'] = ln[6:].rstrip('\t')
        elif hunk is None and ln.startswith('Binary files a/'):   # an old binary replaced or deleted (a new one: /dev/null first)
            f['binary'], f['name'] = True, f['name'] or ln[15:].split(' and ')[0]
        elif ln.startswith('@@'):
            hunk = ([], [])
            f['hunks'].append(hunk)
        elif hunk is not None and ln[:1] and ln[:1] in '-+':
            hunk[ln[0] == '+'].append(ln[1:])
    out = []
    lits = lambda w: {x for g in TOKEN.findall(w) for x in g[:2] if x}
    has = lambda t, where, num=False: re.search((r'(?<![\w.-])' if num else r'(?<![\w.])') + re.escape(t) + r'(?!\w)' + (r'(?!\.\d)' if num else ''), where)
    for f in files:
        name = f['name']
        if name and (TEST_FILE.search(name) or DOC_ONLY.search(name)):
            continue
        if f['binary']:
            out.append((name, 'binary file', ['its old content']))
        moved = {a.strip() for h in f['hunks'] for a in h[1] if a.strip()}
        codes = [[code_of(a, True) for a in h[1]] for h in f['hunks']]
        whole = '\n'.join(c for h in codes for c in h)
        whole_lits = lits(whole)
        for (rem, _), added in zip(f['hunks'], codes):
            new = '\n'.join(added)
            new_lits = lits(new)
            for raw in rem:
                ln, lost = code_of(raw), []
                if not ln.strip() or raw.strip() in moved:
                    continue
                for m in TOKEN.findall(ln):
                    if m[0] or m[1]:
                        t = m[0] or m[1]
                        kept = t in new_lits or t in whole_lits
                    elif m[2]:
                        t = m[2].rstrip('.')
                        kept = has(t, new, True)
                    else:
                        t = m[3].rstrip('.')
                        p = t.split('.')
                        kept = has(t, new) or (len(p) > 1 and not FLAG.match(p[-1]) and has(p[0], new) and all(re.search(r'\.' + re.escape(x) + r'(?!\w)', whole) for x in p[1:]))
                    lost += [] if kept else [t]
                if lost or not name:
                    out.append((name or '(a file the diff header does not name)', ln.strip()[:80], lost or ['its file name']))
                if len(out) >= 5:
                    return out
    return out


def diff_u0(gdir, rng):
    """The diff DEFAULTS reads: fixed a/ b/ prefixes, no external diff or textconv (a user's diff.noprefix or diff.external hides files)."""
    return git(gdir, 'diff', '--no-ext-diff', '--no-textconv', '--src-prefix=a/', '--dst-prefix=b/', '-U0', rng)


def r_defaults(c):
    """Flag un-documented default configuration changes in dev-env changesets."""
    if c.get('kind') != 'dev-env':
        return []
    fix = "keep today's value as the fallback (a new key, or an env / config override whose unset path is the old line); a real change of behaviour is no dev-env change: the normal flow (docs, QA), no --kind dev-env"
    if not c.get('diff'):
        return [('DEFAULTS', 'the diff is not readable: no proof the defaults are unchanged', 'pass --dir <wt> (the branch checked out, origin fetched)')]
    return [('DEFAULTS', f'{f}: "{old}" loses {", ".join(lost[:3])}', fix) for f, old, lost in default_changes(c['diff'])[:5]]


def r_behind(c):
    """BEHIND: a conflict with the target (default off; an org switches it on). Target commits missing with a clean merge are no finding:
    the merge syncs them (ship.md SHIP step); as a finding they held two finished MRs, 2026-12-25."""
    if c.get('state') == 'merged':   # tidy-27: a merged MR is behind by design; the lines were revy noise
        return []
    sync = 'crafty.py wt sync -Dir <wt>, re-run the checks, push --force-with-lease (your own branch)'
    out = [('BEHIND', f'not checked: {c["behindErr"]}', 'git fetch origin <target>, update git to 2.38+, re-run precheck')] if c.get('behindErr') else []
    return out + ([('BEHIND', f'the branch conflicts with its target: {", ".join(c["conflicts"][:5])}', 'resolve them in ' + sync)] if c.get('conflicts') else [])


CMT = re.compile(r'(?:^\s*(?:#(?!\s*(?:include|define|if|ifdef|ifndef|endif|pragma|region|endregion)\b)|//|/?\*|--|<!--)|\s(?://|#|/\*|<!--|--))(.*)$')
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`(?:[^`\\]|\\.)*`')


LOG_CALL = re.compile(r'\b(?:log|logger|LOG|LOGGER|Log|console|Timber)\s*\.\s*(?:trace|debug|info|warn|warning|error|fatal|severe|log)\s*\(')
CHANGELOG = re.compile(r'(?i)(^|/)(changelog|liquibase|migrations?|flyway)(/|[._-])')


SECTION_MAP = re.compile(r'\W*(?:Sections:|L\d+(?:-\d+)? [^·\n]+? ·)')   # a map line has · separators; a plain comment naming a line id still counts


def id_comments(diff, rx):
    """[(file, hit)]: added comment lines (non-doc files) whose text matches rx (mr.commentIds); markers inside strings are no comment;
    a log message or a changelog / migration line counts whole (owner 2026-12-03: no ids in comments, log messages or Liquibase)."""
    out, f = [], ''
    for ln in (diff or '').splitlines():
        if ln.startswith('+++ '):
            f = ln[6:] if ln.startswith('+++ b/') else ''
        elif ln.startswith('+') and f and not DOC_ONLY.search(f):
            code = ln[1:]
            if (CHANGELOG.search(f) or LOG_CALL.search(code)) and not SECTION_MAP.match(code) and (h := rx.search(code)):
                out.append((f, h.group(0)))
            elif (m := CMT.search(QUOTED.sub(lambda q: ' ' * len(q.group(0)), code))) and not SECTION_MAP.match(code[m.start(1):]) \
                    and (h := rx.search(code[m.start(1):])):   # a generated Sections: map names lines, no ids
                out.append((f, h.group(0)))
    return out


def r_id_comment(c):
    """ID-COMMENT: no added comment, log message or changelog line names a task or audit id (mr.commentIds); a bad regex is named."""
    hits = c.get('idHits') or []
    return ([('ID-COMMENT', c['idErr'], 'fix the regex in the kit config' if 'regex' in c['idErr'] else 'run it again')] if c.get('idErr') else []) + \
        ([('ID-COMMENT', f'{len(hits)} added comment(s), log message(s) or changelog line(s) name a task or audit id: ' + ', '.join(f'{f} "{h}"' for f, h in hits[:5]),
           'drop the id from the code; it belongs in the commit, MR and tracker (mr.commentIds)')] if hits else [])


# ---- diff checks: SECRET (gitleaks when installed, else these patterns) and LINT (changed lines + typecheck); a repo whose own commit
# hook runs one (repos[].ownChecks: secrets, ids, lint) skips the kit's copy (owner 2026-12-03: the repo's tooling first)
SECRETS = (('private key', r'-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----'), *((name, rf'\b(?:{start})[\w-]{{{least},}}') for name, start, least in KEYS if least), ('JWT', r'\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}'),
           ('secret literal', r'''(?i)[\w.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\w.-]*["']?\s*[:=]\s*["'](?![^"']*(?:\$\{|\{\{|%\(|<[^>]*>|example|changeme|placeholder|dummy|xxx|\*\*\*))(?!/)(?=[^"'\s]*\d)[^"'\s]{8,}["']'''))
SECRET_RX = [(n, re.compile(x)) for n, x in SECRETS]
KEY_NAMES = {n for n, _, least in KEYS if least}


def added_lines(diff):
    """[(file, line, text)] of a -U0 diff's added lines."""
    out, f, n, left = [], '', 0, 0   # left: lines of the hunk still to come
    for ln in (diff or '').split('\n'):   # git's lines: a form feed ends none
        ln = ln.rstrip('\r')
        if ln.startswith('+++ ') and left <= 0:   # inside a hunk "+++ x" is the added line "++ x"
            f = ln[6:].rstrip('\t') if ln.startswith('+++ b/') else ''
        elif (h := re.match(r'^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))?', ln)):
            n = int(h.group(2))
            left = sum(1 if x is None else int(x) for x in (h.group(1), h.group(3)))
        else:
            left -= ln[:1] in ('+', '-')
            if ln.startswith('+') and f:
                out.append((f, n, ln[1:]))
                n += 1
    return out


def secret_hits(diff, only=()):
    """[(file, line, kind)]: added lines that look like a secret; a test or fixture file only for real key formats (never the value). only: these kinds."""
    return [(f, n, k) for f, n, t in added_lines(diff) for k, rx in SECRET_RX if (not only or k in only and 'gitleaks:allow' not in t) and rx.search(t) and not (k == 'secret literal' and TEST_FILE.search(f))][:20]


def gitleaks(gdir, rng='', staged=False):
    """(hits, err) from gitleaks when installed: (None, '') when it is not (the patterns above run instead)."""
    import shutil
    if not (exe := shutil.which('gitleaks')):
        return None, ''
    a = [exe, 'git', gdir, '--redact', '--no-banner', '--no-color', '--verbose', '--exit-code', '1'] + (['--pre-commit', '--staged'] if staged else [f'--log-opts={rng}'])
    try:
        r = subprocess.run(a, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)   # param-ok: hang bound
    except (OSError, subprocess.SubprocessError) as e:
        return None, f'gitleaks failed ({e})'
    if r.returncode not in (0, 1):
        return None, f'gitleaks exit {r.returncode}: {(r.stderr or "").strip()[:200]}'
    if (bad := re.search(r'(?m)\bfatal: .*$', r.stderr or '')):   # git failed: gitleaks still says "no leaks", exit 0
        return None, f'gitleaks scanned nothing: {bad.group(0).strip()[:200]}'
    rows = re.findall(r'(?ms)^RuleID:\s*(\S+).*?^File:\s*([^\r\n]+?)[ \t]*$.*?^Line:\s*(\d+)', r.stdout + r.stderr)
    return [(f, int(n), f'gitleaks {k}') for k, f, n in rows] or ([('?', 0, 'gitleaks')] if r.returncode == 1 else []), ''


def r_secret(c):
    """SECRET: no added line looks like a secret (gitleaks, else SECRETS); a gitleaks failure is named."""
    hits = c.get('secretHits') or []
    return ([('SECRET', c['secretErr'], 'pass --dir <its worktree>, git fetch origin or fix gitleaks; re-run')] if c.get('secretErr') else []) + \
        ([('SECRET', f'{len(hits)} added line(s) look like a secret: ' + ', '.join(f'{f}:{n} {k}' for f, n, k in hits[:5]),
           'move the value to config or the secret store (secrets.store), never the repo; one already pushed is rotated')] if hits else [])


def lint_facts(gdir, base, head, own=None):
    """(findings, why not run): changed-line lint (lint_changed.py; files the repo's own hook lints skipped) and the typecheck (crafty.py
    check -Step typecheck, memory-gated) of a worktree at head; the package folder of each changed .ts file is one typecheck."""
    at, want = (git(gdir, 'rev-parse', 'HEAD'), git(gdir, 'rev-parse', head)) if gdir else ('', '')
    if silent(at, want):
        return [], silent(at, want)
    if not gdir or at.strip() != want.strip():
        print(f'LINT not run: {gdir or "no checkout"} is not at the checked head {str(head)[:10]}; to lint: crafty.py wt lease -Repo <repo> -Branch <source branch>, '
              'then devtools.py precheck <task> --dir <that worktree>', file=sys.stderr)
        return [], ''   # another checkout: nothing on disk to lint (revy's plain precheck)
    from _kit import params
    kit, out, why = DT.KIT_DIR, [], []
    run = lambda a, t, **k: subprocess.run(a, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=t, **k)
    names = git(gdir, 'diff', '--name-only', '--diff-filter=ACMR', f'{base}...{head}')
    if silent(names):
        return [], silent(names)
    changed = names.splitlines()
    mine = [f for f in changed if not covered(own or {}, 'lint', f)]
    try:
        if mine:   # names on stdin: 345 of them overflow a Windows command line
            r = run([sys.executable, '-X', 'utf8', os.path.join(kit, 'kitlib', 'crafty', 'lint_changed.py'), '--dir', gdir, '--base', base, '--files', '-'], params.num('check.lintSec'), input='\n'.join(mine))
            out += [ln[5:] for ln in r.stdout.splitlines() if ln.startswith('LINT ') and not ln.startswith('LINT SKIPPED')][:10] if r.returncode == 1 else []
            why += [r.stdout.strip()[-200:] or f'lint_changed.py exit {r.returncode}'] if r.returncode not in (0, 1, 4) else []
            for ln in (x for x in r.stdout.splitlines() if x.startswith('LINT SKIPPED')):
                print(f'[precheck] {ln}', file=sys.stderr if '--json' in sys.argv else sys.stdout)   # shown, not a finding or an error: a repo with no linter would block every MR
    except (OSError, subprocess.SubprocessError) as e:   # the typecheck below still runs
        why.append(f'lint_changed.py: {e}')
    try:
        ts = [f for f in changed if re.search(r'\.(ts|tsx|mts|cts)$', f)]
        pk = []
        for f in ts:
            d = os.path.dirname(os.path.join(gdir, f))
            while len(d) > len(gdir) and not os.path.isfile(os.path.join(d, 'tsconfig.json')):
                d = os.path.dirname(d)
            if d not in pk and os.path.isfile(os.path.join(d, 'tsconfig.json')):
                pk.append(d)
        cf = os.path.join(DT.kit_path('cache'), 'precheck-typecheck.json')   # one clean typecheck per package and code state
        try:
            with open(cf, encoding='utf-8') as fh:
                memo = json.load(fh)
        except (OSError, ValueError):
            memo = {}
        import zlib
        edits = git(gdir, 'diff', 'HEAD')
        if silent(edits):   # an unknown state matches no clean run
            return out, '; '.join([*why, silent(edits)])
        state = git(gdir, 'rev-parse', 'HEAD').strip() + '-' + str(zlib.crc32(edits.encode('utf-8', 'replace')))
        for d in pk:
            k, res = f'{os.path.normcase(d)}|{state}|other files', None
            if (res := memo.get(k)) != []:   # [] = a clean run at this state
                r = run([sys.executable, '-X', 'utf8', os.path.join(kit, 'kitlib', 'crafty', 'crafty.py'), 'check', '-Step', 'typecheck', '-Dir', d], params.num('check.typecheckSec'))
                errs = [x.strip() for x in r.stdout.splitlines() if re.search(r'error TS\d+|\[check\].*(FAIL|UNRUN)', x)] or [r.stdout.strip()[-200:]]
                res = errs[:5] if r.returncode and 'has no \'typecheck\' step' not in r.stdout else []
                if not res:   # only a clean run is kept: a failure re-runs, so a deps fix (relinked node_modules) shows (agents dumped and hand-edited this file, 12-18)
                    memo[k] = res
                    os.makedirs(os.path.dirname(cf), exist_ok=True)
                    with open(cf, 'w', encoding='utf-8') as fh:   # after each: a later package's timeout loses none
                        json.dump(dict(list(memo.items())[-200:]), fh)
            out += [f'typecheck {os.path.relpath(d, gdir)}: {e}' for e in res]
    except (OSError, subprocess.SubprocessError) as e:
        why.append(f'{e}')
    return out, '; '.join(why)


def r_lint(c):
    """LINT: no lint finding on changed lines and a clean typecheck (lint_facts); a run that could not start is named."""
    hits = c.get('lintHits') or []
    return ([('LINT', f'not run: {c["lintErr"]}', 're-run precheck when RAM is free (crafty.py gate holds it)' if 'RAM' in c['lintErr'] else 'fix what it names, then run precheck again')] if c.get('lintErr') else []) + \
        ([('LINT', f'{len(hits)} finding(s) on changed lines or in the typecheck: ' + ' · '.join(hits[:5]),
           'fix them (old findings outside your lines never count); a lint suppression carries its reason')] if hits else [])


def own_checks(gdir, repo=''):
    """{check: [path regex] ([] = every file)}: repos[].ownChecks of the repo (by name, alias or the worktree's main checkout folder), the
    checks its own commit hook runs: a list, or {checks, when (a file the hook needs: absent in this worktree = none), paths (globs)}."""
    cd = os.path.abspath(os.path.join(gdir, git(gdir, 'rev-parse', '--git-common-dir').strip() or '.git'))
    # <checkout>/.git, or a submodule's <super>/.git/modules/<name>
    names = {x.lower() for x in (repo, os.path.basename(cd if re.search(r'[\\/]\.git[\\/]modules[\\/]', cd) else os.path.dirname(cd))) if x}
    row = next((r for r in DT.CFG.get('repos') or [] if isinstance(r, dict) and names & {str(x).lower() for x in [r.get('name'), *(r.get('aliases') or []), os.path.basename(str(r.get('checkout') or ''))] if x}), {})
    oc = row.get('ownChecks') or []
    if isinstance(oc, dict):
        if oc.get('when') and not os.path.exists(os.path.join(git(gdir, 'rev-parse', '--show-toplevel').strip() or gdir, str(oc['when']))):
            return {}
        oc, paths = oc.get('checks') or [], [DT.glob_rx(str(g)) for g in oc.get('paths') or []]
    else:
        paths = []
    return {str(x).lower(): paths for x in oc}


def covered(own, check, f):
    """True when the repo's own hook runs this check on file f."""
    return check in own and (not own[check] or any(rx.match(f.replace('\\', '/')) for rx in own[check]))


def diff_facts(gdir, base, head, repo='', lint=True):
    """SECRET, ID-COMMENT and LINT facts of base...head (head 'STAGED': the staged diff, no LINT); files the repo's own hook checks skip
    the kit's copy (owner 2026-12-03: the repo's tooling first, the kit's only where it has none)."""
    c, own, staged = {}, own_checks(gdir, repo), head == 'STAGED'
    lint = lint and not staged and _mode('steps.dev.precheck.LINT', repo, gdir) != 'off'   # lint=False: a report-only scan of an older diff (finish: 179 s run, learny-9)
    unread = lambda why: {'secretErr': why, **({'idErr': why} if DT.cfg('mr.commentIds', '') else {}), **({'lintErr': why} if lint else {})}   # each check holds
    if not staged and not git(gdir, 'merge-base', base, head).strip():   # an unread diff is no clean diff
        return unread(f'nothing checked: {base}...{str(head)[:12]} is not readable in {gdir}')
    diff = git(gdir, 'diff', '--cached', '--no-ext-diff', '--no-textconv', '--src-prefix=a/', '--dst-prefix=b/', '-U0') if staged else diff_u0(gdir, f'{base}...{head}')
    if why := silent(diff):
        return unread(f'nothing checked: {why}')
    if (idrx := DT.cfg('mr.commentIds', '')):
        try:
            c['idHits'] = [h for h in id_comments(diff, re.compile(DT.py_rx(str(idrx)))) if not covered(own, 'ids', h[0])]
        except (re.error, TypeError) as e:
            c['idErr'] = f'mr.commentIds {idrx!r} is no valid regex ({e})'
    if own.get('secrets') != []:   # [] = the hook scans every file: no kit scan
        gl, c['secretErr'] = timed('leaks', gitleaks, gdir, f'{base}..{head}', staged)
        found = secret_hits(diff) if gl is None else gl + [x for x in secret_hits(diff, KEY_NAMES) if x[:2] not in {y[:2] for y in gl}]   # gitleaks lacks some forms of fmt.KEYS
        c['secretHits'] = [h for h in found if not covered(own, 'secrets', h[0])]
    if lint:
        c['lintHits'], c['lintErr'] = timed('lint', lint_facts, gdir, base, head, own)
    return c


def staged_cmd(wt):
    """precheck --staged --dir <wt>: SECRET and ID-COMMENT on the staged diff (crafty.py wt commit, before git commit)."""
    c = diff_facts(wt, '', 'STAGED')
    return r_secret(c) + r_id_comment(c)


def r_body_lines(c):
    """BODY-LINES: the body has a line matching each mr.requiredLines regex; a bad regex is named."""
    out = []
    for rx in c.get('requiredLines') or []:
        try:
            hit = re.search(DT.py_rx(rx) if DT else rx, c.get('body') or '', re.M)
        except re.error as e:
            out.append(('BODY-LINES', f'mr.requiredLines {rx!r} is no valid regex ({e})', 'fix the regex in the kit config'))
            continue
        if not hit:
            out.append(('BODY-LINES', f'the MR body has no line matching {rx!r}', 'add that line to the Summary (mr.requiredLines), re-render the body'))
    return out


def r_pipeline(c):
    """HOW-TESTED: the MR's head pipeline failed or was canceled (precheck passed web !7131 red, tidy-24); running or none: no finding."""
    p = c.get('pipeline') if isinstance(c.get('pipeline'), dict) else {}
    from _kit.host import ci_state
    st = ci_state(str(p.get('status') or '')) if p else 'none'
    return [('HOW-TESTED', f'head pipeline {p.get("id") or ""} {st}' + (f' on {str(p["sha"])[:8]}' if p.get('sha') else ''),
             f'crafty.py pipes -Mrs {c.get("ref") or "<repo>!<iid>"} -Findings names the job; fix, push, precheck again')] if st in ('failed', 'canceled') else []


RULES = (r_title, r_sections, r_prose, r_how_tested, r_pipeline, r_ui, r_docs, r_tracker, r_links, r_commits, r_eol, r_empty, r_scope, r_loop, r_proof, r_defaults,
         r_behind, r_id_comment, r_body_lines, r_secret, r_lint)
KIND_OFF = {'dev-env': {'DOCS', 'PROOF'}}   # a kind's rules that do not apply (no testing docs, no cases)


def run_rules(c):
    return [x for r in RULES for x in r(c) if x[0] not in KIND_OFF.get(c.get('kind'), ())]


# ---- context: texts from the host or the spec, facts from git and the kit's records
def timed(phase, fn, *a, **k):
    """Execute precheck phase fn and record elapsed timing in params observations."""
    t0 = time.monotonic()
    try:
        return fn(*a, **k)
    finally:
        PHASES[phase] = PHASES.get(phase, 0) + time.monotonic() - t0


def _std():
    from kitbag import writing_standards, prose_check
    kinds, banned = writing_standards(DT.KIT_DIR)
    if not kinds:
        return lambda kind, text: [f'{PROSE_UNRUN}: templates.md "Writing standards" not read']
    return lambda kind, text: prose_check(kind, text, kinds[kind], banned) if kind in kinds else []


class Silent(str):
    """'' from a git that failed or was late: no answer, never "nothing changed" (.why: for the finding)."""
    why = ''


def git(gdir, *a):
    """git's stdout; Silent ('') when it fails (devtools.py _run mixes stderr in: 'fatal: ...' read as file names)."""
    from _kit import proc   # on sys.path: devtools imports kitbag first
    r = proc.git(gdir, '-c', 'core.quotepath=false', *a)
    if r.code == 0:
        return r.out
    s = Silent()
    s.why = f"git did not answer in {gdir} (git {a[0]}: {' '.join(str(r.err or f'exit {r.code}').split())[:160]})"
    return s


def silent(*outs):
    """The .why of the first git answer that failed, else ''."""
    return next((o.why for o in outs if isinstance(o, Silent)), '')


def has_commit(gdir, sha):
    """True / False: gdir holds this commit; None when git could not say."""
    out = git(gdir, 'cat-file', '-t', sha)
    return None if silent(out) and not re.search(r'(?i)not a valid object|could not get object', out.why) else out.strip() == 'commit'


def branch_wt(gdir, branch):
    """The worktree on `branch` in gdir's repo ('' none): its wt record holds the scope lease (no --dir: gdir is the main checkout)."""
    for blk in git(gdir, 'worktree', 'list', '--porcelain').split('\n\n') if branch else []:
        ls = blk.splitlines()
        if ls and f'branch refs/heads/{branch}' in ls:
            return ls[0][9:]
    return ''


def merge_conflicts(gdir, base, head):
    """Files a merge of head into base would conflict on (git merge-tree --write-tree, git 2.38+; an older git or a failure: [])."""
    try:
        r = subprocess.run(['git', '-C', gdir, '-c', 'core.quotepath=false', 'merge-tree', '--write-tree', '--name-only', '--no-messages', base, head],   # param-ok: hang bound
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f'git merge-tree failed ({e})'
    if r.returncode not in (0, 1):   # an older git (no --write-tree) or a missing ref: unknown, never a silent pass
        return None, f'git merge-tree exit {r.returncode} (needs git 2.38+ and both refs fetched)'
    return [ln.strip() for ln in r.stdout.splitlines()[1:] if ln.strip()] if r.returncode == 1 else [], ''


def git_facts(gdir, base, head):
    """files, commits (sha, message), eol [(path, raw, real)] between base and head in gdir, and why git gave none ('' = it did)."""
    names = git(gdir, 'diff', '--name-only', f'{base}...{head}')
    files = [ln.strip() for ln in names.splitlines() if ln.strip()]
    log = git(gdir, 'log', '--no-merges', '--format=%H%x1f%B%x1e', f'{base}..{head}')
    commits = [tuple(x.strip().split('\x1f', 1)) for x in log.split('\x1e') if '\x1f' in x]
    outs = [git(gdir, 'diff', '--numstat', *o, f'{base}...{head}') for o in ((), ('--ignore-cr-at-eol',))]
    raw, real = ({ln.split('\t')[2]: int(ln.split('\t')[0]) + int(ln.split('\t')[1]) for ln in o.splitlines() if ln.count('\t') >= 2 and ln.split('\t')[0].isdigit()} for o in outs)
    return files, commits, [] if silent(*outs) else [(p, n, real.get(p, 0)) for p, n in raw.items()], silent(names, log, *outs)


def others_branch(dt, tid, br):
    """True when br is another task's branch and the two share no MR: its lines are not tid's."""
    on, tasks = str(dt.task_of_branch(br) or ''), {str(k).lower(): v for k, v in (dt.read_tracking().get('tasks') or {}).items()}
    mrs = lambda t: {dt._norm_ref(r) for r in (tasks.get(str(t).lower()) or {}).get('mrs') or []} - {None}
    return bool(on) and on.lower() != str(tid).lower() and not mrs(on) & mrs(tid)


def loop_facts(tid):
    ok, ev = DT.local_pass(tid)
    return ok, ev, str((getattr(DT.local_pass, 'last', None) or {}).get('head') or '')


def since_loop(gdir, base, loop, head):
    """Code files changed from the loop's head to head. After a clean rebase only what differs from the loop's own change put on head's base: the
    target's commits are none (LOOP would hold each MR the merge synced, 2026-12-25). A conflict there, no base or git < 2.40: every changed file.
    -> (files, why git gave none)."""
    from _kit import proc
    code = lambda out: [f for f in out.splitlines() if f.strip() and not DOC_ONLY.search(f)]
    bl, bh = (git(gdir, 'merge-base', base, x).strip() if base else '' for x in (loop, head))
    tree = git(gdir, 'merge-tree', '--write-tree', '--no-messages', f'--merge-base={bl}', bh, loop).strip() if bl and bh else ''
    r = proc.git(gdir, '-c', 'core.quotepath=false', 'diff', '--name-only', tree, head) if tree else None
    out = r.out if r and r.code == 0 else git(gdir, 'diff', '--name-only', loop, head)
    return code(out), silent(out)


def code_key(code):
    """A precheck code's one leaf: LOOP -> steps.dev.local, PROOF -> steps.dev.proof, else steps.dev.precheck.<CODE>."""
    return {'LOOP': 'steps.dev.local', 'PROOF': 'steps.dev.proof'}.get(code, f'steps.dev.precheck.{code}')


def _own(d):
    """The repo a worktree's origin names, '' when it cannot be read (the team's value then counts alone)."""
    try:
        return DT.remote(d)[1] if d and os.path.isdir(d) else ''
    except (SystemExit, Exception):
        return ''


def _mode(key, repo='', tree=''):
    """A precheck leaf's mode for this repo (named, else its worktree's origin): the team's, or the repo's own where stricter."""
    team = DT.step(key, DT.CFG)
    if not (DT.CFG.get('steps') or {}).get('byRepo'):
        return team
    from crafty.lib.process_gates import repo_step
    return repo_step(key, repo or _own(tree), DT.CFG, team)


def context(tid, title, body, gdir='', base='', head='', ref='', branch=''):
    """Collect MR, git diff, lint, and prose context dict consumed by precheck rule functions."""
    from _kit.paths import is_kit_tree
    prose = _std()
    dk = DT.docs() if DT.gate_how('mrBody') == 'builtin:testingDocs' or DT.gate_how('finish') == 'builtin:testingDocs' else []
    docs = [{'label': d['mrLabel'], 'rx': DT.doc_link_rx(d), 'url': DT._pub_read(f'{tid}:{d["key"]}').get('url') if tid else ''} for d in dk if d['required'] and tid]
    text = counted(body, DT.FOOTER, [DT.doc_label_rx(d) for d in DT.docs()])
    c = {'task': tid, 'title': title, 'body': body, 'titleFormat': DT.CFG.get('mrTitleFormat') or '', 'tag': DT.TAG if not tid or DT.is_task_id(tid) else '', 'key': timed('tracker', DT.task_key, tid) if tid else '',
         'repo': ref.split('!')[0] if '!' in ref else '', 'sections': list(DT.MR_SECTIONS), 'sectionGaps': DT.doc_section_gaps('mr-body', text), 'docs': docs, 'taskLink': DT.task_link() if not tid or DT.is_task_id(tid) else '',
         'prose': {k: f for k, f in (('mr-title', prose('mr-title', title)), ('mr-body', prose('mr-body', text))) if f},
         'requiredLines': [str(x) for x in DT.cfg('mr.requiredLines', None) or [] if str(x).strip()]}
    if gdir and base and head and _mode('steps.dev.precheck.BEHIND', c['repo'], gdir) != 'off':
        c['conflicts'], c['behindErr'] = timed('behind', merge_conflicts, gdir, base, head)
    if gdir and base and head:
        c.update(diff_facts(gdir, base, head, c['repo']))
        files, commits, eol, c['gitErr'] = git_facts(gdir, base, head)
        c.update(head=head, base=base, uiFiles=[f for f in files if DT.UI_FILES.search(f)], eol=eol, commits=[(s, m, prose('commit', m)) for s, m in commits],
                 codeFiles=[f for f in files if not DOC_ONLY.search(f)],
                 emptyDiff=not files and not c['gitErr'] and bool(git(gdir, 'merge-base', base, head).strip()))   # a failed diff (missing ref, no shared history) is no empty MR
        rn = ((c['repo'] or '').split('/')[-1] or os.path.basename(os.path.normpath(gdir))).lower()
        row = next((r for r in DT.CFG.get('repos') or [] if isinstance(r, dict) and rn in [str(x).lower() for x in [r.get('name'), *(r.get('aliases') or [])]]), {})
        c['marker'], c['commits'] = row.get('commitMarker') or '', repo_style(c['commits'], str(row.get('commitStyle') or ''), is_kit_tree(gdir))
        c['headMsg'] = git(gdir, 'log', '-1', '--format=%B', head) if c['marker'] else ''
        c['globs'] = DT.scope_of(branch_wt(gdir, branch) or gdir, DT.SCOPE, ref)
        c['outside'] = DT.scope_outside(files, c['globs']) if DT.scope_refusal(files, c['globs'], branch, ref, 'precheck') else []   # a recorded scope word passes
    else:
        c['secretErr'] = f'nothing checked: no readable checkout for {ref or "the MR"}'
    if tid:
        c['loopOk'], c['loopEv'], c['loopHead'] = loop_facts(tid)
        here = has_commit(gdir, c['loopHead']) if gdir and c.get('loopHead') and head else False
        if here or here is None:   # another repo's loop head: no comparison
            c['sinceLoop'], why = since_loop(gdir, base, c['loopHead'], head)
            c['gitErr'] = c.get('gitErr') or why
        elif c.get('loopHead'):
            c['loopHead'] = ''   # not this repo's: unknown here, never a false stale-head line
            c.pop('codeFiles', None)
        if 'proof' in DT.VERBS:
            with contextlib.redirect_stdout(io.StringIO()) as o:
                own = c['repo'] or _own(gdir)
                timed('proof', DT.VERBS['proof'], [tid, *(['--repo', own] if own else [])])
            c['proofGaps'] = [ln.split(': ', 1)[1] for ln in o.getvalue().splitlines() if ln.startswith('GAP ')]
    return c


def loop_gap(tid, gdir, base, head):
    """The LOOP rule for one MR head; devtools.py merge runs it too (2026-11-26: a merge passed while precheck refused LOOP)."""
    c = {'task': tid, 'head': head}
    if gdir and head and git(gdir, 'cat-file', '-t', head).strip() != 'commit':   # pushed since the last fetch: its diff read as "no code changed"
        git(gdir, 'fetch', '-q', 'origin', head)
        if git(gdir, 'cat-file', '-t', head).strip() != 'commit':
            return [('LOOP', f'the head {head[:10]} is not in {gdir}: its changes since the loop are unknown', 'git fetch origin there')]
    c['loopOk'], c['loopEv'], c['loopHead'] = loop_facts(tid)
    if gdir and base and head:
        names = git(gdir, 'diff', '--name-only', f'{base}...{head}')
        c['codeFiles'], c['gitErr'] = [f for f in names.splitlines() if f.strip() and not DOC_ONLY.search(f)], silent(names)
    here = has_commit(gdir, c['loopHead']) if gdir and c['loopHead'] and head else False
    if here or here is None:
        c['sinceLoop'], why = since_loop(gdir, base, c['loopHead'], head)
        c['gitErr'] = c.get('gitErr') or why
    elif c['loopHead']:
        c['loopHead'] = ''
        c.pop('codeFiles', None)
    return r_loop(c)


def merge_loop_gap(m, proj, iid, worktree):
    """devtools.py merge: NOT_MERGED text when BODY-LINES (every MR) or the LOOP rule refuses it; LOOP: '' when no task, it passes or --override (logged)."""
    body = str(m.get('description') or m.get('body') or '').replace('\r\n', '\n')   # an MR merged without its required line; its body was fixed nowhere after (2026-12-09)
    bl = r_body_lines({'body': body, 'requiredLines': [str(x) for x in DT.cfg('mr.requiredLines', None) or [] if str(x).strip()]})
    if bl and _mode('steps.dev.precheck.BODY-LINES', proj) == 'block':
        return f'!{iid}: precheck BODY-LINES: {bl[0][1]} -> {bl[0][2]} (devtools.py mr), merge again; a merged MR body is not fixed later\nNOT_MERGED'
    if str(DT.NO_DOCS).lower().startswith('dev-env'):   # the claim that passed the docs gate is checked here, never taken on word (no override)
        tgt, ok = f'origin/{m.get("target_branch") or "main"}', bool(worktree and os.path.isdir(worktree))
        if bad := r_defaults({'kind': 'dev-env', 'diff': diff_u0(worktree, f'{tgt}...{m.get("sha") or "HEAD"}') if ok else ''}):
            return f'!{iid}: precheck DEFAULTS: {bad[0][1]} -> {bad[0][2]}\nNOT_MERGED'
    tid, pol = DT._mr_task(m, proj, iid), _mode('steps.dev.local', proj)   # off: no loop gate here either (precheck's own run skips it)
    gaps = loop_gap(tid, worktree if worktree and os.path.isdir(worktree) else '', f'origin/{m.get("target_branch") or "main"}', m.get('sha') or '') if tid and pol != 'off' else []
    if gaps and pol == 'warn':
        print(f'WARNING !{iid}: precheck LOOP (warn): {gaps[0][1]}')
        return ''
    for g in [g for g in gaps if 'has no head' in g[1]]:   # SKILL.md's checkpoint lines wrote no head (150 of 343): a warning, never a refusal
        print(f'WARNING !{iid}: precheck LOOP: {g[1]}')
        gaps.remove(g)
    if not gaps:
        return ''
    if DT.OVERRIDE:
        DT.kitlog('calls', 'loop-override', {'task': tid, 'mr': f'{proj}!{iid}', 'reason': DT.OVERRIDE})
        return ''
    return f'!{iid}: precheck LOOP: {gaps[0][1]} -> {gaps[0][2]}; --override "<why>" passes, logged\nNOT_MERGED'


def merged_base(wt, head, rows):
    """The newest head sha of the task's other MRs already merged (prechecked at their merge) that head builds on, else '': finish checks
    only the commits after it, never a paired MR's merged and reviewed code (a task with several MRs could never publish its doc).
    head itself counts unless an open MR has it: a merged MR's worktree has nothing new (after a squash its diff is still the whole MR)."""
    best, n = '', None
    for r in rows:
        for sha in ([str(r[5] or ''), str(r[9] or '')] if len(r) > 9 else [str(r[5] or '')]):   # a merged MR's branch is deleted: its head may be unknown here, its merge / squash commit (r[9]) is on the target
            if r[8] != 'merged' or not sha or subprocess.run(['git', '-C', wt, 'merge-base', '--is-ancestor', sha, head], capture_output=True).returncode:
                continue
            n_ = git(wt, 'rev-list', '--count', f'{sha}..{head}')
            if silent(n_):   # unknown: no base, the whole diff is checked
                continue
            k = int(n_.strip() or 0)
            if (k or not any(x[8] == 'opened' and x[5] == sha for x in rows)) and (n is None or k < n):
                best, n = sha, k
    return best


def area_hits(hits, globs):
    """The (file, ...) hits inside the area globs; a gitleaks failure row ('?') stays."""
    return [h for h in hits or [] if h[0] == '?' or not DT.scope_outside([str(h[0]).replace('\\', '/')], globs)]


def finish_lint_gap(tid):
    """devtools.py finish: SECRET, ID-COMMENT and LINT of the worktree the task's loop checkpoint names (-Dir) as one refusal line;
    '' when they pass, are off by policy or no worktree is recorded or left (a warning: a finish after the merge). A worktree that
    moved on: the loop head itself is checked; unreadable there: refused (site-look 2026-12-09 skipped them), --override '<why>' logged."""
    ok, ev = DT.local_pass(tid)
    last = getattr(DT.local_pass, 'last', None) or {}
    wt, hd = str(last.get('dir') or ''), str(last.get('head') or '')
    if not (wt and os.path.isdir(wt)):
        print(f'[finish] {tid}: no worktree on its loop checkpoint (-Dir) or it is gone: precheck SECRET / LINT not run here', file=sys.stderr)
        return ''
    head, br = 'HEAD', git(wt, 'rev-parse', '--abbrev-ref', 'HEAD').strip()
    if hd and (others_branch(DT, tid, br) or subprocess.run(['git', '-C', wt, 'merge-base', '--is-ancestor', hd, 'HEAD'], capture_output=True).returncode):
        if not subprocess.run(['git', '-C', wt, 'cat-file', '-e', f'{hd}^{{commit}}'], capture_output=True).returncode:
            head = hd   # the worktree holds another branch now: the loop head's own diff
        elif DT.OVERRIDE:
            DT.kitlog('calls', 'finish-lint-override', {'task': tid, 'dir': wt, 'head': hd, 'reason': DT.OVERRIDE})
            return ''
        else:
            return (f'precheck SECRET / LINT not run: loop head {hd[:8]} is not readable in {wt} (another branch now) -> '
                    'record the loop checkpoint again with -Dir <the branch worktree>, or --override "<why>" (logged)')
    try:
        rows = mr_targets(tid, [], '', None)
    except (SystemExit, Exception):   # tracker / host unreadable: the whole diff, as before
        rows = []
    gd = lambda p: os.path.normcase(git(p, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()) if p else ''   # r[3] is the main checkout
    mine = gd(wt)   # the open MR's target: the lines the MR adds, no other
    mr_base = next((r[4] for r in rows if r[8] == 'opened' and mine and gd(r[3]) == mine and (r[6] == br if head == 'HEAD' else r[5] == hd)), '')
    full, mb = mr_base or f'origin/{DT.target_of(wt) or "main"}', merged_base(wt, head, rows)
    c = diff_facts(wt, mb or full, head)
    globs = DT.scope_of(wt, DT.SCOPE)
    if globs:   # an area subtask: its own files only, not the feature diff's other files
        n0 = len(r_secret(c)) + len(r_id_comment(c))
        c.update({k: area_hits(c.get(k), globs) for k in ('secretHits', 'idHits')})
        if n0 > len(r_secret(c)) + len(r_id_comment(c)):
            print(f'[finish] {tid}: hit(s) outside the area {globs} left to their own subtask', file=sys.stderr)
    if mb:   # a merged paired MR's lines are reported, never a refusal: a person may have merged it without the kit's precheck
        fc = diff_facts(wt, full, mb, lint=False)   # only the merged part (full..mb): mb..head is c's scan, never scanned twice (learny-11: 179 s finish)
        if globs:
            fc['secretHits'] = area_hits(fc.get('secretHits'), globs)
        old = r_secret(fc)
        if old:
            print(f'[finish] {tid}: {len(old)} SECRET finding(s) in paired MRs already merged (base {mb[:8]}), not blocking: {old[0][1][:200]}', file=sys.stderr)
    bad = [x for x in r_secret(c) + r_id_comment(c) + r_lint(c) if _mode(code_key(x[0]), tree=wt) == 'block']
    return '; '.join(f'precheck {code}: {p} -> {fix}' for code, p, fix in bad)


def branch_task(tid, branch):
    """The tracked subtask a branch names (a parent task id with a subtask's MR: TITLE, key and PROOF read the subtask), else tid."""
    sub = DT.task_of_branch(branch)
    return sub if tid and sub and sub.lower() != str(tid).lower() and sub in (DT.read_tracking().get('tasks') or {}) else tid


def mr_targets(tid, refs, wt, spec):
    """[(ref, title, body, gdir, base, head, branch, head pipeline, MR state, merge / squash commit)] for each MR to check."""
    host = DT.host_kind(DT.GITLAB_HOST)
    if spec:   # before the MR opens: the rendered texts, the worktree's head
        s = DT.load_spec(spec)   # a file (BOM too) or inline JSON, as mr --spec reads it
        tgt = DT.target_of(wt) or 'main'
        return [('spec inline' if str(spec).lstrip().startswith('{') else f'spec {os.path.basename(spec)}', DT.mr_spec_title(s), DT.render_mr_body(s), wt, f'origin/{tgt}', 'HEAD',
                 git(wt, 'rev-parse', '--abbrev-ref', 'HEAD').strip(), None, 'opened')]
    if not refs and wt:
        host, proj = DT.remote(wt)
        src = DT._run(['git', '-C', wt, 'rev-parse', '--abbrev-ref', 'HEAD']).strip()
        ex = DT._host('mr.list', type=host, repo=proj, state='opened', source_branch=src)
        refs = [x.get('web_url') for x in ex if isinstance(x, dict) and x.get('web_url')] if isinstance(ex, list) else []
    tracked = not refs
    refs = refs or ((DT.read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or []
    out = []
    for ref in refs:
        r = DT._norm_ref(ref)
        if not r:
            raise SystemExit(f'precheck: {ref!r} is no <repo>!<iid> or MR URL')
        m = DT._host('mr.get', type=host, repo=DT._ref_path(host, r[0]), n=r[1])
        if not isinstance(m, dict) or not m.get('title'):
            raise SystemExit(f'precheck: {ref} not readable ({str(m)[:160]})')
        if tracked and (own := DT.task_of_branch(m.get('source_branch') or '')) and own.lower() != str(tid).lower():   # a task-wide run flagged other tasks' MRs
            print(f'precheck {tid}: {ref} skipped: its branch is task {own}\'s (precheck {own}, or --mr {ref})', file=sys.stderr)
            continue
        co = wt if wt and str(DT.remote(wt)[1]).split('/')[-1].lower() == r[0].split('/')[-1].lower() else DT.checkout_of(r[0])   # --dir is one repo's worktree
        gdir = co if co and os.path.isdir(co) else ''
        if gdir:
            DT._run(['git', '-C', gdir, 'fetch', '-q', 'origin', m.get('target_branch') or 'main', *([] if m.get('state') == 'merged' else [m.get('source_branch') or ''])])   # merged: its branch is gone
        out.append((f'{r[0]}!{r[1]}', m['title'], str(m.get('description') or m.get('body') or ''), gdir, f'origin/{m.get("target_branch") or "main"}', m.get('sha') or '', m.get('source_branch') or '', m.get('head_pipeline'), m.get('state') or '', m.get('merge_commit_sha') or m.get('squash_commit_sha') or ''))
    return out


# ---- verb: precheck <task> [--mr <ref> ...] [--dir <wt>] [--spec <mr.json>] [--kind dev-env] [--json] | selftest
def precheck_cmd(argv):
    """CLI entrypoint for `devtools.py precheck` and selftest."""
    if argv[:1] == ['selftest']:
        return selftest()
    opt = lambda k: argv[argv.index(k) + 1] if k in argv[:-1] else ''
    refs = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == '--mr']
    vals = {opt(k) for k in ('--dir', '--spec', '--scope', '--scope-ok', '--kind')} | set(refs)
    kind = opt('--kind')
    if kind not in KIND_OFF and '--kind' in argv:
        print(f'precheck: --kind {kind!r} is no kind ({", ".join(KIND_OFF)})', file=sys.stderr)
        return 2
    if '--staged' in argv:   # crafty.py wt commit: the staged diff, before git commit
        if not opt('--dir'):
            print('precheck --staged needs --dir <wt>', file=sys.stderr)
            return 2
        bad = [x for x in staged_cmd(opt('--dir')) if _mode(code_key(x[0]), tree=opt('--dir')) != 'off']
        for code, p, fix in bad:
            print(f'PRECHECK staged {code}: {p} -> {fix}')
        return 1 if any(_mode(code_key(x[0]), tree=opt('--dir')) == 'block' for x in bad) else 0
    DT.SCOPE_OK = opt('--scope-ok') or DT.SCOPE_OK   # a person's scope word (decide record -Gate scope)
    DT.SCOPE = opt('--scope') or DT.SCOPE   # the area globs (the brief's agents[].paths): a branch with no lease or scope log was 'no area'
    tid = next((a for a in argv if not a.startswith('-') and a not in vals), '')
    if not (tid or refs or opt('--dir')) or argv[:1] in (['-h'], ['--help']):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    wt = opt('--dir')
    if wt and not tid:
        tid = DT.task_of_branch(DT._run(['git', '-C', wt, 'rev-parse', '--abbrev-ref', 'HEAD']).strip())
    if not kind and tid and ((DT.read_tracking().get('tasks') or {}).get(tid) or {}).get('onMerged') == ['closed']:
        kind = 'dev-env'   # its track record (track add -OnMerged closed): revy's plain precheck reads the same rules
        print(f'precheck {tid}: kind dev-env from its track record (onMerged closed): DOCS and PROOF off, DEFAULTS on', file=sys.stderr)
    t0 = time.monotonic()
    import threading   # the task's tracker read (task_key, memoized) overlaps the fetch + host reads: 2.9 of 7.7 s measured
    pre = threading.Thread(target=DT.task_key, args=(tid,), daemon=True) if tid else None
    if pre:
        pre.start()
    for i, ref in enumerate(refs):   # a bare iid ('9521' or '!9521'): the repo of the task's tracked MR with that iid, else the worktree's remote
        if re.fullmatch(r'!?\d+', str(ref).strip()):
            n = str(ref).strip().lstrip('!')
            mine = [x for x in ((DT.read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or [] if str(x).endswith(f'!{n}')]
            repo = mine[0].rsplit('!', 1)[0] if len(mine) == 1 else (DT.remote(wt)[1] if wt else '')
            if not repo:
                print(f'precheck: bare MR {ref} needs its repo: --mr <repo>!{n} (or --dir <wt>)', file=sys.stderr)
                return 2
            refs[i] = f'{repo}!{n}'
    found, warned, todo = [], [], timed('targets', mr_targets, tid, refs, wt, opt('--spec'))
    if pre:
        timed('tracker', pre.join)
    if not todo:
        print(f'precheck {tid}: no MR (pass --mr, --dir with an open MR, or --spec mr.json)', file=sys.stderr)
        return 2
    for ref, title, body, gdir, base, head, branch, pipe, state, *_ in todo:
        c = context(branch_task(tid, branch), title, body.replace('\r\n', '\n'), gdir, base, head, ref, branch)
        c.update(pipeline=pipe, ref=ref, state=state)
        if state == 'merged':   # its branch is gone: a head not here was checked at its merge
            c['secretErr'] = ''
        if kind:
            c.update(kind=kind, diff=diff_u0(gdir, f'{base}...{head}') if gdir and base and head else '')
        if gdir and base and head and not c.get('globs'):   # a silent SCOPE read as in-area (lessons 2026-12-05/06)
            print(f'SCOPE: no area for {ref or branch} (no --scope, wt lease -Scope or scope log for {branch or "its branch"}): not checked', file=sys.stderr if '--json' in argv else sys.stdout)
        for code, problem, fix in run_rules(c):   # steps.dev.precheck.<CODE>: block | warn (printed, not counted) | off
            if (pol := _mode(code_key(code), ref.split('!')[0] if '!' in ref else '', gdir)) != 'off':
                (warned if pol == 'warn' else found).append({'mr': ref, 'code': code, 'problem': problem, 'fix': fix})
    for f in warned:   # --json: stdout stays the blocking rows, the warn rows go to stderr
        print(f"PRECHECK-WARN {f['mr']} {f['code']}: {f['problem']} -> {f['fix']}", file=sys.stderr if '--json' in argv else sys.stdout)
    if '--json' in argv:
        print(json.dumps(found, indent=1, ensure_ascii=False))
    else:
        for f in found:
            print(f"PRECHECK {f['mr']} {f['code']}: {f['problem']} -> {f['fix']}")
        print(f'precheck {tid or "-"}: {len(found)} problem(s) in {len(todo)} MR(s)' + ('' if found else ' - ask for review'))
    took = {k: round(v, 1) for k, v in sorted(PHASES.items(), key=lambda kv: -kv[1])}   # the call log only: stderr read as the call's error (learny-3-crafty-p1)
    DT.kitlog('calls', 'precheck-timing', {'task': tid, 'mrs': len(todo), 'total': round(time.monotonic() - t0, 1), **took})
    return 1 if found else 0


# ---- selftest: each rule on a fixed context (no git, no host)
def selftest():
    """Run built-in unit checks for precheck rules."""
    res = []
    ex = lambda what, cond: res.append(print(f'{"PASS" if cond else "FAIL"} precheck: {what}') or bool(cond))
    codes = lambda c: {x[0] for x in run_rules(c)}
    body = ('## Summary\nSave orders. https://t/t/T1\n## Changes\n- Save\n## How tested\n| Check | Result |\n|---|---|\n| tests | PASS |\n'
            'Not run: nothing\n## Risks\n- none known: one field\n## Links\n- Testing doc: https://d/1\n- Producer: web!12\n')
    rx = re.compile(r'(?im)^[ \t>*_|-]*Testing doc:[ \t*_|]*(\[[^\]\n]*\]\()?(https?://|[A-Za-z]:[\\/])\S')
    good = {'task': 'T1', 'title': 'fix: save the order - ORD (CU-T1) (web)', 'body': body, 'titleFormat': '{type}: {change} - {code} ({tag}{task}) ({repo})', 'tag': 'CU-',
            'sections': ['## Summary', '## Changes', '## How tested', '## Risks', '## Links'], 'docs': [{'label': 'Testing doc', 'rx': rx, 'url': 'https://d/1'}],
            'taskLink': 'https://t/t/', 'uiFiles': [], 'commits': [('a' * 40, 'fix: save the order', [])], 'eol': [('a.ts', 4, 4)], 'loopOk': True, 'loopHead': 'abc1234', 'head': 'abc1234ff'}
    ex('a clean MR passes every rule', run_rules(good) == [])
    ex('TITLE: a conventional scope title misses the org format', 'TITLE' in codes({**good, 'title': 'fix(cypress): pin replay answers (T1)'}))
    ex('TITLE: no repo suffix on an MR of a known repo', 'TITLE' in codes({**good, 'repo': 'web', 'title': 'fix: save the order - ORD (CU-T1)'}))
    ex('TITLE: empty {code} and {repo} dropped as fmt_line drops them', not {x[0] for x in r_title({**good, 'title': 'fix: save the order (CU-T1)'})} and not r_title({**good, 'title': 'fix: save the order (CU-T1) (web)'}))
    ex('TITLE: default format, empty scope, task id', not title_rx('{type}({scope}): {change} ({task})', 'T1', '').match('feat: x (T2)') and title_rx('{type}({scope}): {change} ({task})', 'T1', '').match('feat: x (T1)'))
    ex('TITLE: a keyed task ends with [KEY]', title_rx('', 'T1', '', 'ORD-1').match('feat(web): save [ORD-1]') and not title_rx('', 'T1', '', 'ORD-1').match('feat(web): save (T1)'))
    ex('TITLE: a set mrTitleFormat wins for a keyed task too (its [KEY] form misses); no format set: [KEY]', not r_title({**good, 'key': 'ORD-1'}) and 'TITLE' in codes({**good, 'key': 'ORD-1', 'title': 'fix(web): save [ORD-1]'})
       and not r_title({**good, 'titleFormat': '', 'key': 'ORD-1', 'title': 'fix(web): save [ORD-1]'}))
    ex('finish scan: an area subtask keeps its own files\' hits (and a gitleaks failure row), drops the feature diff\'s others',
       area_hits([('web/a.ts', 3, 'AWS key'), ('cypress/env.json', 1, 'AWS key'), ('?', 0, 'gitleaks')], ['web/**']) == [('web/a.ts', 3, 'AWS key'), ('?', 0, 'gitleaks')])
    ex('SECTIONS: a missing Risks section', 'SECTIONS' in codes({**good, 'body': body.replace('## Risks\n- none known: one field\n', '')}))
    ex('PROSE: findings of the prose check', 'PROSE' in codes({**good, 'prose': {'mr-body': ['300 words (max 260)']}}))
    ex('PROSE: footer, doc lines, Tags, Follow-ups and Notes are uncounted', counted('a\n- Testing doc: https://d\nTags: x\n## Follow-ups\n- y\n## Notes\n- z\nFOOT', 'FOOT', [re.compile(r'(?i)^[ \t>*_|-]*Testing doc:')]).split() == ['a'])
    ex('HOW-TESTED: no table, no Not run line', len([x for x in run_rules({**good, 'body': body.replace('| Check | Result |\n|---|---|\n| tests | PASS |\nNot run: nothing\n', 'tests passed\n')}) if x[0] == 'HOW-TESTED']) == 2)
    ex('HOW-TESTED: a red cross next to PASS', 'HOW-TESTED' in codes({**good, 'body': body.replace('| tests | PASS |', '| tests | ❌ PASS 48/48 |')}))
    ex('UI: UI files and no UI line', 'UI' in codes({**good, 'uiFiles': ['src/a.html']}))
    ui = lambda v: 'UI' in codes({**good, 'uiFiles': ['src/a.html'], 'body': body.replace('Not run: nothing', 'Not run: nothing' + chr(10) + 'UI: ' + v)})
    ex('UI: a word is no proof', all(ui(v) for v in ('none', 'pending', 'n/a', 'todo', 'looks fine')))
    ex('UI: a link or a path is', not any(ui(v) for v in ('e2e/a.spec.ts', 'https://x.test/shot', '[shot](u)', 'shot.png', 'Shot.PNG', 'login.feature',
                                                  'none changed visually; screenshot https://x.test/a', 'N/A for mobile, web: [shot](https://x)')))
    ex('UI: "not a UI change" with UI files changed', 'UI' in codes({**good, 'uiFiles': ['src/a.html'], 'body': body.replace('Not run: nothing', 'Not run: nothing\nUI: not a UI change')}))
    ex('DOCS: "Testing doc: see task" is no link', 'DOCS' in codes({**good, 'body': body.replace('Testing doc: https://d/1', 'Testing doc: see task')}))
    ex('TRACKER: no task link', 'TRACKER' in codes({**good, 'body': body.replace('https://t/t/T1', 'T1')}))
    ex('LINKS: a sibling MR named without its URL', 'LINKS' in codes({**good, 'body': body + '- JT java MR (producer)\n'}))
    ex('COMMITS: a WIP head and a prose finding', len([x for x in run_rules({**good, 'commits': [('b' * 40, 'wip: java released with uncommitted work', []), ('c' * 40, 'Fix', ['subject misses conv'])]}) if x[0] == 'COMMITS']) == 2)
    ex('COMMITS: a head without repos[].commitMarker; with it, no marker set, or an unread head: none', 'COMMITS' in codes({**good, 'marker': '☑ hooks', 'headMsg': 'fix: x'}) and 'COMMITS' not in codes({**good, 'marker': '☑ hooks', 'headMsg': 'fix: x\n\n☑ hooks'}) and 'COMMITS' not in codes({**good, 'headMsg': 'fix: x'}) and 'COMMITS' not in codes({**good, 'marker': '☑ hooks', 'headMsg': ''}))
    ex('EOL: 486 lines of which 8 real', 'EOL' in codes({**good, 'eol': [('A.java', 486, 8)]}))
    ex('HOW-TESTED: an open MR with no file change fires; a merged one or a diff does not', 'HOW-TESTED' in codes({**good, 'emptyDiff': True, 'state': 'opened'})
       and 'HOW-TESTED' not in codes({**good, 'emptyDiff': True, 'state': 'merged'}) and 'HOW-TESTED' not in codes(good))
    ex('SCOPE: a file outside the globs', 'SCOPE' in codes({**good, 'globs': ['src/orders/**'], 'outside': ['src/chat/a.ts']}))
    ex('LOOP: none, not PASS, and code changed after the PASS head', all('LOOP' in codes({**good, **x}) for x in ({'loopOk': None}, {'loopOk': False}, {'head': 'def5678', 'sinceLoop': ['src/a.ts']})))
    ex('LOOP: a PASS with no head while code changed; no task: no LOOP', 'LOOP' in codes({**good, 'loopHead': '', 'codeFiles': ['a.ts']}) and 'LOOP' not in codes({**good, 'task': '', 'loopOk': None}))
    ex('LOOP: only docs changed after the PASS head', 'LOOP' not in codes({**good, 'head': 'def5678', 'sinceLoop': []}))
    ex('LOOP: PASS owner word passes a changed head; the two words elsewhere do not', 'LOOP' not in codes({**good, 'head': 'def5678', 'sinceLoop': ['a.ts'], 'loopEv': 'PASS owner word: ship it'})
       and all('LOOP' in codes({**good, 'head': 'def5678', 'sinceLoop': ['a.ts'], 'loopEv': e}) for e in ('PASS, no owner word needed', 'round 2 PASS, owner word not needed')))
    ex('PROOF: proof gaps', 'PROOF' in codes({**good, 'proofGaps': ["check T1 (ui): no PASS case with UI evidence"]}))
    ex('BEHIND: a conflict and an unread check each fire; no conflict or a merged MR: none', len([x for x in run_rules({**good, 'conflicts': ['a.ts'], 'behindErr': 'git merge-tree exit 129'}) if x[0] == 'BEHIND']) == 2
       and 'BEHIND' not in codes({**good, 'conflicts': []}) and 'BEHIND' not in codes({**good, 'conflicts': ['a.ts'], 'state': 'merged'}))
    idd = ('diff --git a/A.java b/A.java\n--- a/A.java\n+++ b/A.java\n@@ -1 +1,4 @@\n+// fix for RP-022\n+int x = 1; // CU-86abc\n+String s = "RP-022";\n+// keep the order\n'
           '+String t = "Order #RP-023";\n+String u = "see // RP-024";\n+#include "RP-025.h"\n+x = 1 -- RP-026\n'
           'diff --git a/notes.md b/notes.md\n--- a/notes.md\n+++ b/notes.md\n@@ -1 +1 @@\n+RP-022 done\n')
    hits = id_comments(idd, re.compile(r'\b(?:[A-Z]{2,4}-\d{2,}|CU-\w+)\b'))
    ex(f'ID-COMMENT: full-line, trailing // and -- comments hit; strings, an #include, a plain comment and a doc file do not ({hits})', hits == [('A.java', 'RP-022'), ('A.java', 'CU-86abc'), ('A.java', 'RP-026')] and 'ID-COMMENT' in codes({**good, 'idHits': hits}))
    smd = 'diff --git a/w.js b/w.js\n--- a/w.js\n+++ b/w.js\n@@ -1 +1,3 @@\n+// Sections: L16 args · L78 record-args ·\n+//   L358 verify · L729 learn\n+#   L53 track lines · L536 task ids\n+// see L16\n+// L17 fix the crash\n'
    ex('ID-COMMENT: a generated Sections: map and its continuation line are no ids; other comments still hit', id_comments(smd, re.compile(r'\b[A-Z]\d{2}\b')) == [('w.js', 'L16'), ('w.js', 'L17')])
    lgd = ('diff --git a/A.java b/A.java\n--- a/A.java\n+++ b/A.java\n@@ -1 +1,2 @@\n+log.info("retry for RP-030");\n+String v = "RP-032";\n'
           'diff --git a/db/changelog/c.xml b/db/changelog/c.xml\n--- a/db/changelog/c.xml\n+++ b/db/changelog/c.xml\n@@ -1 +1 @@\n+<changeSet id="RP-031-col" author="a">\n')
    lgh = id_comments(lgd, re.compile(r'\b[A-Z]{2,4}-\d{2,}\b'))
    ex(f'ID-COMMENT: an id in a log message and a changelog line hits; a plain string does not ({lgh})', lgh == [('A.java', 'RP-030'), ('db/changelog/c.xml', 'RP-031')])
    sd = ('diff --git a/app/a.ts b/app/a.ts\n--- a/app/a.ts\n+++ b/app/a.ts\n@@ -3 +3,4 @@\n+const k = "AKIAABCDEFGHIJKLMNOP";\n+password: "hunter2hunter2",\n'
          '+password: "${DB_PASSWORD}",\n+apiKey = "changeme-please"\n'
          'diff --git a/tests/f.ts b/tests/f.ts\n--- a/tests/f.ts\n+++ b/tests/f.ts\n@@ -1 +1,2 @@\n+token: "abcdefgh12345",\n+-----BEGIN RSA PRIVATE KEY-----\n')
    sh = secret_hits(sd)
    ex(f'SECRET: a key format and a literal hit with file:line, a placeholder does not; a test file only for a real key ({sh})',
       sh == [('app/a.ts', 3, 'AWS key'), ('app/a.ts', 4, 'secret literal'), ('tests/f.ts', 2, 'private key')] and 'SECRET' in codes({**good, 'secretHits': sh})
       and not any('hunter2' in x[1] for x in run_rules({**good, 'secretHits': sh})))
    plain = ("const TOKEN_STORAGE_KEY = 'access_token';", "tokenUrl: '/oauth/token'", 'PASSWORD_RESET_PATH = "/api/password/reset"',
             '"resetTokenExpired": "RESET_TOKEN_EXPIRED"', "confirmPassword: 'confirmPassword'")
    ph = secret_hits('+++ b/app/k.ts\n@@ -0,0 +1,5 @@\n' + ''.join(f'+{x}\n' for x in plain))
    ex(f'SECRET: identifiers, paths and constants named like a secret are no secret ({ph})', ph == [])
    ex('LINT: changed-line findings fire, a lint that did not run is a finding, none pass', 'LINT' in codes({**good, 'lintHits': ['a.ts:4 warning no-unused-vars']})
       and 'LINT' in codes({**good, 'lintErr': 'RAM'}) and not {'LINT', 'SECRET'} & codes(good))
    ocf, ogt = DT.CFG.get('repos'), globals()['git']
    try:   # repos[].ownChecks: the repo's hook runs the check on its paths, only in a worktree that has its file
        globals()['git'] = lambda *a, **k: ''
        DT.CFG['repos'] = [{'name': 'web', 'ownChecks': {'checks': ['secrets', 'lint'], 'when': 'precheck.py', 'paths': ['app/**']}}]
        on, off = own_checks(os.path.dirname(os.path.abspath(__file__)), 'web'), own_checks(os.getcwd() + '/no-such-dir', 'web')
        DT.CFG['repos'] = [{'name': 'web', 'ownChecks': ['ids']}]
        ls = own_checks('.', 'web')
        DT.CFG['repos'] = [{'name': 'foo', 'ownChecks': ['ids']}]   # a nested submodule: <super>/.git/modules/libs/foo
        globals()['git'] = lambda d, *a, **k: '/s/.git/modules/libs/foo' if '--git-common-dir' in a else ''
        sub = own_checks('/s/libs/foo')
    finally:
        globals()['git'] = ogt
        DT.CFG.pop('repos') if ocf is None else DT.CFG.update(repos=ocf)
    ex(f'ownChecks: covered paths skip the kit copy, others and a worktree without its file keep it; a list covers every file; a nested submodule finds its row ({on} {off} {ls} {sub})',
       covered(on, 'secrets', 'app/a.ts') and not covered(on, 'secrets', 'hm/a.ts') and not covered(on, 'ids', 'app/a.ts') and off == {} and covered(ls, 'ids', 'x/y.java')
       and covered(sub, 'ids', 'a.java'))
    ex('ID-COMMENT: a bad mr.commentIds is named as a config fault', any('no valid regex' in x[1] and 'kit config' in x[2] for x in run_rules({**good, 'idErr': 'mr.commentIds ( is no valid regex'})))
    rsc = [('a' * 40, 'shop/web-ui: save the order on edit', [CONV]), ('b' * 40, 'feat(web): save it', [])]
    rs = repo_style(rsc, '^(?:shop/web-ui|root): .{20,}')
    ex('COMMITS: repos[].commitStyle replaces the conv rule: a match passes, a miss is named, case as wt commit; unset: unchanged', rs[0][2] == [] and 'misses repos[].commitStyle' in rs[1][2][0] and repo_style(rsc, '') == rsc
       and repo_style([('c' * 40, 'Feat: x', [CONV])], '^feat')[0][2] == [])
    ex('BODY-LINES: a bad or .NET-style regex is a finding, no crash', len([x for x in run_rules({**good, 'requiredLines': ['(Yes|No', '^(?<v>## Summary)']}) if x[0] == 'BODY-LINES']) == 1)
    ex('BODY-LINES: a required line missing fires; present or none required: none', 'BODY-LINES' in codes({**good, 'requiredLines': [r'^Customer-visible change: (Yes|No)\b']})
       and 'BODY-LINES' not in codes({**good, 'requiredLines': [r'^Customer-visible change: (Yes|No)\b'], 'body': body.replace('Save orders.', 'Save orders.\nCustomer-visible change: No')}))
    # --kind dev-env (owner 2026-11-26): no testing docs or cases; the diff keeps every default
    hd = lambda f, old, new: f'diff --git a/{f} b/{f}\n--- a/{f}\n+++ b/{f}\n@@ -1 +1 @@\n' + ''.join(f'-{x}\n' for x in old) + ''.join(f'+{x}\n' for x in new)
    keep = hd('app/config.py', ['    BASE_URL = "https://svc.example"', 'def run_it('], ['    # a lane sets BASE_URL; unset = today', '    BASE_URL = (os.getenv("BASE_URL") or "https://svc.example").rstrip("/")', 'def run_it(*, cmd, **kw):', 'def run_proc('])
    dev = {**good, 'kind': 'dev-env', 'docs': [{'label': 'Testing doc', 'rx': re.compile('never'), 'url': ''}], 'proofGaps': ['no cases'], 'diff': keep}
    ex('dev-env: DOCS and PROOF off, an env override that keeps the old value as its fallback passes; without the kind both fire, no DEFAULTS', run_rules(dev) == [] and {'DOCS', 'PROOF'} <= codes({**dev, 'kind': ''}) and 'DEFAULTS' not in codes({**dev, 'kind': '', 'diff': hd('a.py', ['T = 30'], ['T = 60'])}))
    dc = lambda f, old, new: default_changes(hd(f, old, new))
    lost = [dc('a.py', ['TIMEOUT = 30'], ['TIMEOUT = 60']), dc('conf/app.yml', ['host: db.internal'], ['host: db.lane']), dc('a.py', ['x = "keep"'], []), dc('a.py', ['mode = fast_path(a)'], ['mode = slow_path(a)'])]
    ex('DEFAULTS: a changed number, an unquoted config value, a dropped line and a changed call each lose the old value', all(len(x) == 1 for x in lost) and lost[0][0][2] == ['30'] and lost[1][0][2] == ['db.internal'] and 'DEFAULTS' in codes({**dev, 'diff': hd('a.py', ['TIMEOUT = 30'], ['TIMEOUT = 60'])}))
    # review of 755f8356: each of these passed the first cut of the rule
    rows = (('a.json', '"enabled": true,', '"enabled": false,', 'true'), ('a.py', 'x = cfg.get("debug", False)', 'x = cfg.get("debug", True)', 'False'), ('a.py', 'c = make_client(PROD_HOST, "api")', 'c = make_client(LANE_HOST, "api")', 'PROD_HOST'),
            ('a.py', 'timeout = 30', '# timeout = 30', 'timeout'), ('a.py', 'timeout = 30', 'timeout = 60  # was 30', '30'), ('a.py', 'x = -1', 'x = 1', '-1'), ('a.py', 'x = 1', 'x = -1', '1'), ('pom.xml', '<profile>prod</profile>', '<profile>lane</profile>', 'prod'),
            ('a.js', 'audit.log(event)', '', 'audit.log'), ('A.java', 'throw new ForbiddenException();', '', 'throw'), ('run.sh', '--spring.profiles.active=prod', '--spring.profiles.active=lane', 'prod'), ('a.h', '#define TIMEOUT 30', '#define TIMEOUT 60', '30'), ('a.css', 'color: #fff', 'color: #000', 'fff'))
    miss = [r for r in rows if not any(r[3] in x[2] for x in dc(r[0], [r[1]], [r[2]] if r[2] else []))]
    ex(f'DEFAULTS: a flipped boolean, a swapped name, a commented-out or comment-kept value, a sign, an XML value, a dropped call, a -- flag, a #define and a colour each lose a token ({miss})', not miss)
    same = [dc('tests/test_a.py', ['assert x == 3'], ['assert x == 4']), dc('docs/a.md', ['port 80'], ['port 81']), dc('a.py', ['# was 30'], ['# now 60']), dc('a.py', ['import os'], ['import os, sys']), dc('a.py', ["name = 'a'"], ['name = "a"']),
            dc('a.py', ['T = 30  # seconds'], ['T = int(env("T", 30))  # sec']), default_changes(hd('my notes.md', ['port 80'], ['port 81']).replace('my notes.md\n', 'my notes.md\t\n')),
            default_changes(hd('a.py', ['TIMEOUT = 30'], ['import lane']) + '@@ -9 +9 @@\n+TIMEOUT = 30\n'), default_changes('diff --git a/k.bin b/k.bin\nnew file mode 100644\nBinary files /dev/null and b/k.bin differ\n')]
    ex('DEFAULTS: tests, docs, comments, an added name, a quote-style change, a changed trailing comment, a doc path with a space, a line moved between hunks and a new binary are no default; an unread diff fails closed', same == [[]] * 9 and 'DEFAULTS' in codes({**dev, 'diff': ''}))
    # second review round: dotted numbers, a longer string, a swapped object, a value kept only in an added comment; a call moved into a helper passes
    two = lambda f, old, new, more: hd(f, old, new) + '@@ -9,0 +9 @@\n' + ''.join(f'+{x}\n' for x in more)
    hole = [dc('.env', ['DB_HOST=127.0.0.1'], ['DB_HOST=10.0.0.5']), dc('compose.yml', ['image: mysql:8.0.42'], ['image: mysql:8.0.43']), dc('a.py', ['p = "db"'], ['p = "db2"']), dc('a.py', ['h = c.get("host")'], ['h = c.get("port") or ghost']),
            default_changes(two('a.py', ['h = creds.get("host")'], ['h = other.get("host")'], ['def f(creds):'])), default_changes(two('a.py', ['h = cfg.dev.host'], ['h = cfg.prod.host'], ['dev = 1'])),
            dc('a.py', ['T = 30'], ['T = 60 #30']), dc('a.c', ['T = 30;'], ['T = 60; /* 30 */']), dc('a.sql', ['SET t = 30'], ['SET t = 60 -- 30']), dc('a.py', ['T = SHORT'], ['T = LONG'])]
    ex(f'DEFAULTS: a dotted number, a longer string, another key, a swapped object, a value left only in an added comment each lose a token ({[i for i, x in enumerate(hole) if not x]})', all(hole))
    helper = two('config.py', ['    "host": creds.get("host"),'], ['    "host": _lane_host("DB_HOST", creds),'], ['def _lane_host(name, creds):', '    return os.getenv(name) or creds.get("host")'])
    ex('DEFAULTS: a call moved into a new helper of the same file keeps its object, member and string; at most 5 rows', default_changes(helper) == [] and len(default_changes(''.join(hd(f'f{i}.py', ['T = 30'], ['T = 60']) for i in range(9)))) == 5)
    hid = [default_changes('diff --git k.py k.py\n--- k.py\n+++ k.py\n@@ -1 +1 @@\n-TIMEOUT = 30\n+TIMEOUT = 60\n'), default_changes('diff --git a/k.jks b/k.jks\nBinary files a/k.jks and b/k.jks differ\n')]
    ex('DEFAULTS: a diff whose header names no file (diff.noprefix) and a replaced binary fail closed', all(len(x) == 1 for x in hid) and hid[1][0][0] == 'k.jks')
    # devtools.py merge runs the LOOP rule too (2026-11-26: a merge passed while precheck refused LOOP); an owner word passes
    mt, lf, gt, g, cf, st0 = DT._mr_task, loop_facts, git, globals(), DT.cfg, DT.step
    try:
        DT.cfg = lambda k, df=None: None if k == 'mr.requiredLines' else cf(k, df)   # an org's required lines: no BODY-LINES on these bodiless MRs
        DT._mr_task, g['loop_facts'] = (lambda *a: 'T1'), (lambda t: (None, '', ''))
        pol = {'steps.dev.local': 'block'}   # the person's own layers never steer these cases
        DT.step = lambda k, c=None: pol.get(k) or st0(k, c)
        none = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', '')
        pol['steps.dev.local'] = 'off'
        loff = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', '')
        pol['steps.dev.local'] = 'warn'
        with contextlib.redirect_stdout(io.StringIO()) as o:
            lwarn = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', '')
        pol['steps.dev.local'] = 'block'
        ex('merge: LOOP off merges with no loop, warn prints and merges (every route reads the policy)', loff == '' and lwarn == '' and 'LOOP (warn)' in o.getvalue())
        g['loop_facts'] = lambda t: (True, 'PASS owner word: ship', 'old1234')
        own = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', '')
        g['loop_facts'], g['git'] = (lambda t: (True, 'round 1 PASS', '')), (lambda d, *a: 'a.ts\n')
        with contextlib.redirect_stdout(io.StringIO()) as o:
            headless = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', os.getcwd())
        ex('merge: no loop checkpoint -> NOT_MERGED naming LOOP; an owner word merges; a headless PASS warns, merges', 'precheck LOOP' in none and none.endswith('NOT_MERGED') and own == '' and headless == '' and 'has no head' in o.getvalue())
        nd, DT.NO_DOCS, g['loop_facts'] = getattr(DT, 'NO_DOCS', ''), 'dev-env lane settings', (lambda t: (True, 'PASS owner word: ship', ''))
        g['git'] = lambda d, *a: hd('a.py', ['TIMEOUT = 30'], ['TIMEOUT = 60'])
        chg = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', os.getcwd())
        g['git'] = lambda d, *a: keep
        kept, unread = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', os.getcwd()), merge_loop_gap({'sha': 'abc'}, 'g/r', '7', '')
        DT.NO_DOCS = 'foundation area M'
        g['git'] = lambda d, *a: hd('a.py', ['TIMEOUT = 30'], ['TIMEOUT = 60'])
        fnd, DT.NO_DOCS = merge_loop_gap({'sha': 'abc'}, 'g/r', '7', os.getcwd()), nd
        ex("merge --no-docs 'dev-env ...': a changed default or an unread diff -> NOT_MERGED naming DEFAULTS, kept defaults merge; a foundation reason runs no DEFAULTS", 'precheck DEFAULTS' in chg and chg.endswith('NOT_MERGED') and kept == '' and 'DEFAULTS' in unread and fnd == '')
    finally:
        DT._mr_task, g['loop_facts'], g['git'], DT.cfg, DT.step = mt, lf, gt, cf, st0
    flg, g['finish_lint_gap'] = finish_lint_gap, (lambda t: 'precheck SECRET: 1 added line(s) look like a secret: a.ts:3 AWS key -> move it')
    try:
        DT.finish('T1', '-')
        fr = ''
    except SystemExit as e:
        fr = str(e)
    finally:
        g['finish_lint_gap'] = flg
    ex(f'finish: a SECRET / LINT gap refuses it before anything is written ({fr})', fr.startswith('finish T1: precheck SECRET') and fr.endswith('Nothing was written.'))
    import tempfile
    with tempfile.TemporaryDirectory() as td:   # finish: a paired MR already merged is not checked again, only what came after it
        sh = {}
        subprocess.run(['git', '-C', td, 'init', '-q'], capture_output=True)
        for i in 'abc':
            open(os.path.join(td, 'f.txt'), 'w').write(i)
            subprocess.run(['git', '-C', td, 'add', '.'], capture_output=True)
            subprocess.run(['git', '-C', td, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', i], capture_output=True)
            sh[i] = git(td, 'rev-parse', 'HEAD').strip()
        row = lambda s, st: ('r!1', 't', '', td, 'origin/main', s, 'b', None, st)
        ex('finish: the newest merged paired MR the head builds on is the base; the head itself only when no open MR has it; an open one and a stranger are not',
           merged_base(td, sh['c'], [row(sh['a'], 'merged'), row(sh['b'], 'merged'), row('0' * 40, 'merged'), row(sh['b'], 'opened')]) == sh['b']
           and merged_base(td, sh['c'], [row(sh['c'], 'merged')]) == sh['c'] and merged_base(td, sh['c'], [row(sh['c'], 'merged'), row(sh['c'], 'opened')]) == ''
           and merged_base(td, sh['c'], [row(sh['b'], 'opened')]) == ''
           and merged_base(td, sh['c'], [(*row('0' * 40, 'merged'), sh['b'])]) == sh['b'])   # head unknown here (branch deleted): its merge commit
    sv = (DT._host, DT.read_tracking, DT.task_of_branch, DT._run)
    try:
        DT.read_tracking, DT._run = (lambda: {'tasks': {'T1': {'mrs': ['web!1', 'web!2']}}}), (lambda *a, **k: '')
        DT._host = lambda v, **a: {'title': 't', 'source_branch': f"f/T{a.get('n')}", 'sha': 'x', 'state': 'opened'} if v == 'mr.get' else None
        DT.task_of_branch = lambda b: b.split('/')[-1]
        with contextlib.redirect_stderr(io.StringIO()) as e:
            own, named = [t[0] for t in mr_targets('T1', [], '', '')], [t[0] for t in mr_targets('T1', ['web!2'], '', '')]
        ex('targets: a task-wide run skips a tracked MR of another task\'s branch, a named --mr is kept', own == ['web!1'] and named == ['web!2'] and 'web!2 skipped' in e.getvalue())
        DT.read_tracking = lambda: {'tasks': {'T1': {}, 'T1S': {}}}
        ex('subtask: a branch naming a tracked subtask runs the checks on it (any case), an untracked id or the parent keeps the parent id',
           branch_task('T1', 'f/T1S') == 'T1S' and branch_task('T1', 'f/t1') == 'T1' and branch_task('T1', 'f/T9') == 'T1' and branch_task('T1', 'f/T1') == 'T1')
    finally:
        DT._host, DT.read_tracking, DT.task_of_branch, DT._run = sv
    wx = {'name': 'x', 'run': 'wave-x', 'mandate': ['m'], 'agents': [{'id': 'A', 'task': 'T1', 'items': 'T1 S1'}, {'id': 'B', 'task': 'T1', 'items': 'T1 S2', 'dependsOn': ['A']}]}
    osum = owner_summary(wx, {'T1': {'scope': {'in': 'orders list', 'out': 'exports'}, 'decisions': [
        {'id': 'D1', 'question': 'Paging?', 'options': [{'id': 'A', 'text': '50 rows'}], 'chosen': 'A', 'by': 'owner 2026-12-07'},
        {'id': 'D2', 'question': 'Sort?', 'options': [{'id': 'B', 'text': 'newest first'}], 'chosen': 'B', 'why': 'as today', 'by': 'briefy-1 pending owner'}]}})
    ex('owner summary (owner 2026-12-07): a decision the owner did not make is NEW (head count, NEW line, its row with why); areas in merge order; scope in / out',
       '**Result:** feature, 2 area(s), 2 decision(s), 1 NEW (briefy decided, the owner has not seen): T1 D2\n\n' in osum
       and '- **NEW** `T1` D2 (briefy-1 pending owner): Sort? -> B: newest first · why: as today' in osum and '- `T1` D1 (owner 2026-12-07): Paging? -> A: 50 rows\n' in osum
       and osum.index('1. `A`') < osum.index('2. `B` (T1): T1 S2 · after A') and '- `T1` out: exports' in osum and 'b.owner.md' in DT.wave_files(wx, 'b.md'))
    two = owner_summary({**wx, 'specs': ['T1', 'T2']}, {t: {'decisions': [{'id': 'D1', 'question': 'Paging?', 'chosen': 'A', 'by': 'owner 2026-12-07'}]} for t in ('T1', 'T2')})
    ex('owner summary: a decision shared by linked tasks is one row naming them', two.count(' D1 (') == 1 and '- `T1,T2` D1 (owner 2026-12-07)' in two and ', 1 decision(s)' in two)
    return 0 if all(res) else 1


# ---- areas: devtools.py render wave-brief refuses a brief's area ids and a split whose areas should be one (kitlib/tests/bossy_tests/test_task_clock.py)
def area_repos(x):
    """An area's repos, lower case: a list or a ',; '-separated string."""
    v = x.get('repos')
    return {r.strip().lower() for r in re.split(r'[,;\s]+', ' '.join(map(str, v)) if isinstance(v, list) else str(v or '')) if r.strip()}


def brace_alts(g):
    """A path glob -> one glob per {a,b} name (as guard_context's, which only guard_client may load)."""
    m = re.search(r'\{([^{}]*)\}', g)
    return [y for a in m.group(1).split(',') for y in brace_alts(g[:m.start()] + a.strip() + g[m.end():])] if m else [g]


def area_gaps(s):
    """A numbered area-<AREA>[-n] id (owner 2026-11-24: ids say what they cover). The split (owner 2026-11-25: each MR costs pipelines
    and builds; split only into disjoint files that run in parallel, else one item and one MR per repo per task): two areas sharing a
    file glob (repos shared or unnamed; a glob named in `overlaps` = a listed one-line hook), or one waiting on another in the same
    repo and task (never parallel)."""
    from fnmatch import fnmatch
    ags, ov = s.get('agents') or [], set(re.findall(r'(?:\{[^{}`]*\}|[^\s,;`])+', str(s.get('overlaps') or '')))
    num = [str(x.get('id')) for x in ags if re.match(r'^area-[A-Za-z]{2,6}(?:-\d+)?$', str(x.get('id') or ''))]
    if num:
        return [f'numbered area ids {", ".join(num)}: name each by what it covers (<feature>-<topic>: ask-prompts, web-orders), or leave the id to the renderer (agents[].area words)']
    repos = area_repos
    near = lambda x, y: not repos(x) or not repos(y) or bool(repos(x) & repos(y))
    stem = lambda g: re.split(r'[*?\[]', g.replace('\\', '/'), 1)[0]
    lit = lambda g: stem(g) == g   # a file, no wildcard
    one = lambda g, h: g == h or (fnmatch(h, g) if lit(h) else fnmatch(g, h) if lit(g) else
                                  bool(stem(g) and stem(h) and (stem(g).startswith(stem(h)) or stem(h).startswith(stem(g)))))
    hit = lambda g, h: any(one(a, b) for a in brace_alts(g) for b in brace_alts(h))
    out = []
    for i, x in enumerate(ags):
        for y in ags[i + 1:]:
            seq = x.get('id') in (y.get('dependsOn') or []) or y.get('id') in (x.get('dependsOn') or [])   # one waits on the other: never parallel (a ship-alone task)
            if near(x, y) and not seq and (sh := sorted({g for g in x.get('paths') or [] for h in y.get('paths') or [] if hit(g, h) and g not in ov and h not in ov})):
                out.append(f'areas {x.get("id")} and {y.get("id")} share {", ".join(sh)}: one area (one item, one MR per repo per task), or the one-line hook\'s glob in overlaps')
            for p, c in ((x, y), (y, x)):
                if p.get('id') in (c.get('dependsOn') or []) and (c.get('task') or s.get('task')) == (p.get('task') or s.get('task')) and repos(p) & repos(c):
                    out.append(f'area {c.get("id")} waits on {p.get("id")} in {", ".join(sorted(repos(p) & repos(c)))} for one task: never parallel, one area')
    return out


def group_areas(s, mode='area'):
    """buildy.grouping area (owner 2026-12-01: "multiple tasks of the same area in a single MR, saving compute, testing and pipelines"):
    areas of different tasks sharing a repo and a path glob -> one agent, one MR per repo, linked to every task (tasks); task: each
    its own area; shipAlone: true keeps an area out. The first area's id stays; dependsOn and contracts follow the merge."""
    from fnmatch import fnmatch
    ags = [dict(a) for a in s.get('agents') or []]
    if mode != 'area' or len(ags) < 2:
        return s
    repos = area_repos
    stem = lambda g: re.split(r'[*?\[]', g.replace('\\', '/'), 1)[0]
    one = lambda g, h: g == h or fnmatch(h, g) or fnmatch(g, h) or bool(stem(g) and stem(h) and (stem(g).startswith(stem(h)) or stem(h).startswith(stem(g))))
    hit = lambda g, h: any(one(a, b) for a in brace_alts(g) for b in brace_alts(h))
    task = lambda x: x.get('task') or s.get('task') or ''
    same = lambda x, y: repos(x) == repos(y) and bool(repos(x)) and any(hit(g, h) for g in x.get('paths') or [] for h in y.get('paths') or [])
    into, out = {}, []
    for a in ags:
        host = next((o for o in out if not a.get('shipAlone') and not o.get('shipAlone') and task(a) not in o['tasks'] and same(o, a)), None)
        if not host:
            out.append({**a, 'tasks': [task(a)] if task(a) else []})
            continue
        into[a['id']] = host['id']
        host['tasks'] += [task(a)]
        host['items'] = ', '.join(x for x in (str(host.get('items') or ''), str(a.get('items') or '')) if x)
        host['paths'] = list(dict.fromkeys([*(host.get('paths') or []), *(a.get('paths') or [])]))
        host['dependsOn'] = list(dict.fromkeys([*(host.get('dependsOn') or []), *(a.get('dependsOn') or [])]))
        for k in ('complex', 'migrations'):
            host[k] = bool(host.get(k) or a.get(k)) or None
        if a.get('note'):
            host['note'] = ' '.join(x for x in (host.get('note'), a['note']) if x)
    if not into:
        return s
    sub = lambda v: [sub(x) for x in v] if isinstance(v, list) else re.sub(r'[^,;\s]+', lambda m: into.get(m[0], m[0]), str(v)) if v else v
    for o in out:
        o['dependsOn'] = [d for d in dict.fromkeys(into.get(d, d) for d in o.get('dependsOn') or []) if d != o['id']] or None
        if len(o['tasks']) < 2:
            o.pop('tasks')
        else:   # devy's prompt carries the note: ship.md "In a /buildy wave", grouped tasks
            o['note'] = ' '.join(x for x in (o.get('note'), f'GROUPED TASKS {", ".join(o["tasks"])}: one MR per repo for all (ship.md "In a /buildy wave").') if x)
    return {**s, 'agents': [{k: v for k, v in o.items() if v is not None} for o in out],
            'contracts': [{**c, 'producer': sub(c.get('producer')), 'consumers': sub(c.get('consumers'))} for c in s.get('contracts') or []]}


def owner_summary(s, specs=None):
    """<brief>.owner.md (owner 2026-12-07: "summarize what briefy told the other agents"): scope, the split in merge order and every
    spec decision, the ones the owner did not make marked NEW; the launch gate (outcomes.py plan_gate) asks the owner to start it.
    Prose kind kit-report; fields cut, never the list. specs: {task: spec data} (selftest); else each `specs` / area task's stored spec."""
    cut = lambda t, n=130: (lambda x: x if len(x) <= n else x[:n].rsplit(' ', 1)[0] + ' ...')(re.sub(r'\s+', ' ', str(t or '')).strip())
    tasks = list(dict.fromkeys(t for t in [*(s.get('specs') or []), s.get('task'), *[a.get('task') for a in s['agents']]] if t))
    data = {t: (specs or {}).get(t) if specs is not None else DT.spec_rec(t).get('data') for t in tasks}
    scope, seen, decs, new = [], {}, [], []
    for t, d in data.items():
        sc = (d or {}).get('scope')
        for k in ('in', 'out'):
            if isinstance(sc, dict) and sc.get(k):
                scope.append(f"- `{t}` {k}: {cut('; '.join(map(str, sc[k])) if isinstance(sc[k], list) else sc[k])}")
        for x in [x for x in (d or {}).get('decisions') or [] if isinstance(x, dict)]:   # one decision linked to several tasks: one row naming them (12-11 signal)
            seen.setdefault((str(x.get('id')), cut(x.get('question'), 400), str(x.get('chosen'))), (x, []))[1].append(t)
    for x, ts in seen.values():
            t = ','.join(ts)
            by = str(x.get('by') or 'unknown')
            mine = re.match(r'(?i)owner\b', by) is None   # anyone but the owner: briefy, a default, a pending ask
            opt = next((o.get('text') for o in x.get('options') or [] if isinstance(o, dict) and str(o.get('id')) == str(x.get('chosen'))), '')
            decs.append(f"- {'**NEW** ' if mine else ''}`{t}` {x.get('id')} ({by}): {cut(x.get('question'), 110)} -> {x.get('chosen')}{': ' + cut(opt, 90) if opt else ''}"
                        + (f' · why: {cut(x.get("why"), 80)}' if mine and x.get('why') else ''))
            new += [f'{t} {x.get("id")}'] if mine else []
    waves, waits = DT.wave_order(s)
    areas = [f"{w}. `{i}` ({a.get('task') or s.get('task') or 'no task'}): {cut(a.get('items'), 110)}{' · after ' + ', '.join(waits[i]) if waits[i] else ''}"
             for w, grp in waves for i in grp for a in s['agents'] if a['id'] == i]
    res = (f"**Result:** {s.get('mode') or 'feature'}, {len(s['agents'])} area(s), {len(decs)} decision(s), {len(new)} NEW (briefy decided, the owner has not seen)"
           + (f": {', '.join(new)}" if new else ''))
    w = DT.prose_width('kit-report') - 2
    wrap = lambda x: __import__('textwrap').fill(x, w, subsequent_indent='  ', break_long_words=False, break_on_hyphens=False)
    return '\n'.join(map(wrap, [f"# Plan {s.get('run') or s.get('name')}", '', res, '', '## Scope', *(scope or ['- n/a — no spec scope']), '',
                                '## Areas (merge order)', *areas, '', '## Decisions', *(decs or ['- n/a — no spec decisions'])])) + '\n'


def register(dt):
    """Register precheck rules and hooks with devtools module dt."""
    global DT
    DT = dt
    dt.VERBS['precheck'] = precheck_cmd
    dt.area_gaps = area_gaps
    dt.group_areas = group_areas
    dt.RENDERERS['owner-summary'], dt.SPEC_NEEDS['owner-summary'], wf = (lambda s: owner_summary(dt.wave_ids(s))), ('agents',), dt.wave_files
    dt.wave_files = lambda s, p: {**wf(s, p), os.path.splitext(p)[0] + '.owner.md': owner_summary(dt.wave_ids(s))}   # beside the brief
    dt.merge_loop_gap = merge_loop_gap
    dt.title_gap = title_gap
    fin = dt.finish

    def finish(tid, *a, **k):   # owner 2026-12-03: no done while SECRET, ID-COMMENT or LINT fails
        if bad := finish_lint_gap(tid):
            raise SystemExit(f'finish {tid}: {bad}. Nothing was written.')
        return fin(tid, *a, **k)
    dt.finish = finish
