"""devtools.py (python -X utf8 devtools.py <verb>): tracker / git-host / docs helpers for agents (crafty steps 6-7). Host and
project: the worktree's `origin`; MR target: its crafty.py wt record. Tracker reads and status changes: crafty.py tracker.

 finish <taskId> <testing.md|url|-> [review] [--ai <ai.md|url>] [--prose-ok "<why>"] [--quality-ok "<why>"]   the docs given
  (steps.policy.gates.finish builtin:testingDocs) by key after the local loop PASS, links block, status; `cases`: from the cases spec
 cases add|result|round|render|show|clear|drop <task> ...   the task's test cases (one spec): goals file, AI doc, human doc
 mr <worktree> --spec <mr.json> [target] [--prose-ok "<why>"] [--check]   an MR from the current branch, title (mrTitleFormat) and
  body (templates.md "MR spec") from the spec (its `title` wins; `draft: true`: a Draft MR); --check: gates only; target: wt
  record, else repos[].targets (two: refused)
 spec write|link|gaps|show <task|subject> ...   the task's or a subject's spec doc (versioned; finish refuses S-ids no case cites); spec --help: the JSON fields
 render <kind> <spec.json> [<out file>]   an artefact from its spec (mr-title mr-body commit final-report retro wave-brief owner-summary)
 brief <wave-brief.md> <agent id>   that agent's part: Sections map, prose, its table rows (never Read the whole brief)
  mr: over its prose limits refused (exit 1); --prose-ok keeps a brief's format; code over docs.<kind>.code: --code-ok "<owner's words>"
 finish / mr / doc --key <task>:testing-*: the prior-work gate (crafty.py prior -Task <id> first); --override "<why>" passes, logged
 followups <findings.json> <mr url> ...   non-blocking review findings -> each MR's "## Follow-ups"
 note <mr url> "<line>"   one line (a doc link) on an MR / PR: git-host mr.note (a comment), else a body line
 mr / merge [--scope "<glob>,.."] [--scope-ok <decision id>]: a diff outside the area (--scope, else the wt lease / -Scope record;
  merge: both) is refused naming the files; --scope-ok = a person's decide record -Gate scope -Item <branch>, logged;
  mr <worktree> --scope-ok <id> alone: the open MR's area checked again, its title and body kept
 merge <worktree> <iid> [--override "<why>"] [--no-docs "<why>"]   merge now (repos[].mergeMethod; green / no CI) or arm
  merge-when-green, waits <= 90 s; last line: a merge_word (NOT_MERGED also: a bug fix with no local repro in its AI doc,
  --override passes; the AI doc's quality gaps, doc --quality-ok passes); --no-docs: no human-facing change, logged
 doc "<title>" <file.html|.md> [parent] [--type <t>] [--key <task|run>:<kind> [--mode append|replace] [--label <l>]] [--dry-run] [--quality-ok "<why>"]
  publish a document (reports.type), prints its URL/path; --key: one doc (.state/published), a dated round each (testing docs:
  the quality gaps of testing.md "Test cases" refused; --quality-ok "<why; who checks instead>" waives them, logged, as finish)
  --run <cells.json> [--run-id <id>] (pokey finalize): each human doc row's Result / Evidence from its checks (newest run decides)
 docgaps --key <task>:testing-doc --run <cells.json> [--run-id <id>]   human doc rows no run covers
 relayout <key|doc url> ...   republish a --key doc with the current layout
 evidence "<name>" [--parent <id>] [--folder <id>] [--files-from <list>] [--key <k>] [--dry-run] <file> ...   host evidence -> JSON
 keepboth <file> [...]   rebase conflicts: keep OURS then THEIRS
 selftest   offline self-test (and each plugin's)
Exit codes: 0 ok · 1 problem (refused, conflict) · 2 usage error · 3 reports.type names no report adapter.
Sections: L52-95 config · L97-182 run · L185-388 tracker · L391-698 process · L701-769 git host · L772-891 scope · L894-1142 MR ·
  L1145-1495 merge · L1499-1737 docs · L1740-2091 publish · L2094-2530 testing-doc quality (owner 2026-12-10) ·
  L2533-2857 artefact verbs · L2860-2872 plugins · L2875-3239 selftest · L3242-3383 CLI
Config (..\\kit.local.json): "tracker" (crafty.py tracker, default none), "reports" + "driveParent" (doc / evidence:
kit.example.json reports._readme), "gitHost" / "githubHost".
"""
import contextlib, difflib, fnmatch, glob, html, importlib.machinery, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, time, zlib
from datetime import datetime, timezone

KIT = os.path.dirname(os.path.abspath(__file__))
KIT_DIR = os.path.dirname(os.path.dirname(KIT))   # the kit (.claude)
os.environ['GIT_OPTIONAL_LOCKS'] = '0'   # probes never rewrite the index
sys.path.insert(0, os.path.join(KIT_DIR, 'kitlib', 'bossy'))
from kitbag import kit_path, kit_param, kit_stamp, locked, audited, state_read, state_write, task_index, task_file, read_tracking, kitlog, board_live, owner_active, step, plugin, resolve_config, config_layers, run as kit_run, param_obs   # shared
from _kit.steps import off_under, step_on   # noqa: E402  (kitbag put kitlib on the path)
from _kit import host as khost   # noqa: E402
from _kit.paths import glob_rx as _glob_rx   # noqa: E402


# ---- config: the settings layers (a kit worktree reads the main clone's), report adapters, plugin verbs
CFG = resolve_config(config_layers(KIT_DIR))   # org < personal < machine (SETUP.md "Org layer")
try:   # vocab.json: the built-in vocabulary _kit reads too (statuses, tracker vendors, testing docs)
    VOCAB = json.load(open(os.path.join(KIT, 'vocab.json'), encoding='utf-8'))
except Exception:
    VOCAB = {}


def cfg(path, default=None):
    """kit.local.json value at a dotted path; missing / None / '' -> default (_kit.config.setting)."""
    cur = CFG
    for p in path.split('.'):
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return default if cur is None or cur == '' or cur == [] else cur


def py_rx(rx):
    """A .NET regex (named groups (?<n>...)) -> Python's (?P<n>...)."""
    return re.sub(r'\(\?<(?=[A-Za-z_])', '(?P<', rx or '')


GWS = shutil.which('gws')
RCFG = CFG.get('reports') or {}
REPORT_TYPE = (os.environ.get('KIT_REPORT_TYPE') or RCFG.get('type') or 'markdown').lower()
ADAPTERS = {'report': {}}   # kind -> name -> {verb: fn(a)}
VERBS = {}                  # plugin CLI verbs: name -> fn(argv) -> exit code


def _part(name):
    """Run devtools_<name>.py (sections moved out of this file) in this module's namespace: same globals, cached bytecode."""
    path = os.path.join(KIT, f'devtools_{name}.py')
    exec(importlib.machinery.SourceFileLoader(f'devtools_{name}', path).get_code(f'devtools_{name}'), globals())


def _todo(verb):
    raise SystemExit(f'adapter verb {verb} is a stub (kitbag.py new adapter): implement it first')


def no_report_adapter():
    """reports.type names no adapter (built in or kitlib/crafty/adapters/report_<type>.py): exit 3."""
    print(f'reports.type {REPORT_TYPE}: no such report adapter (kitlib/crafty/parity.json adapters.report)', file=sys.stderr)
    sys.exit(3)

# ---- run: CLI calls and their arguments
# reads retry transient errors (2 s, 6 s) in one deadline; writes never (a lost reply would duplicate)
TRANSIENT = re.compile(r'(?i)timed? ?out|connection (reset|refused|closed|aborted)|could not resolve|no such host|unreachable|dial tcp|\bEOF\b|TLS handshake|temporar|\b(429|500|502|503|504)\b|bad gateway|service unavailable|too many requests')
STOP_AT = [0.0]   # auto_merge's deadline


def _is_write(cmd):
    s = [str(c) for c in cmd[1:]]
    m = next((s[i + 1] for i, c in enumerate(s[:-1]) if c in ('-X', '--method')), 'GET')
    return m.upper() != 'GET' or any(w in s[:4] for w in ('create', 'merge', 'update', 'comment', 'note', 'edit', 'close', 'upload', 'delete'))


CMD_META = re.compile(r'[<>|&^%!"()]')


def _argv(cmd):
    """cmd.exe re-parses a .cmd / .bat shim's args (< > | & ^ % in user text redirect or vanish): run an npm shim's target directly."""
    exe = str(cmd[0])
    if os.name != 'nt' or not exe.lower().endswith(('.cmd', '.bat')):
        return cmd
    try:
        shim = open(exe, encoding='utf-8', errors='replace').read()
    except OSError:
        shim = ''
    dp0, m = os.path.dirname(exe), re.search(r'"%dp0%\\([^"%]+\.(js|mjs|cjs|exe))"\s+%\*', shim)
    if m:
        target = os.path.join(dp0, m.group(1))
        node = os.path.join(dp0, 'node.exe') if os.path.isfile(os.path.join(dp0, 'node.exe')) else shutil.which('node')
        return [target, *cmd[1:]] if m.group(2) == 'exe' else [node, target, *cmd[1:]]
    bad = next((str(c) for c in cmd[1:] if CMD_META.search(str(c))), None)
    if bad:
        raise SystemExit(f'{os.path.basename(exe)} is a cmd.exe shim and this argument has cmd characters (< > | & ^ % ! " ( )): {bad[:80]}'
                         ' - nothing was run; call the real program instead')
    return cmd


def net_sec():
    return min(120, int(os.environ.get('KIT_NET_TIMEOUT_SEC') or (CFG.get('net') or {}).get('timeoutSec') or 120))


def _run(cmd, cwd=None, check=False, write=None, sec=None):
    if not cmd[0]:
        raise SystemExit(f'CLI not found on PATH for: {cmd[1:3]}')
    write = _is_write(cmd) if write is None else write   # on the CLI's own words, before the shim swap shifts them
    cmd = _argv(cmd)
    sec = sec or net_sec()   # whole deadline; sec: the caller's (an idempotent retry with more time)
    tries, delay, hangs = 1 if write else max(1, int(os.environ.get('KIT_NET_TRIES') or 3)), 2, 0
    end = min(time.time() + sec, STOP_AT[0] or float('inf'))
    for i in range(1, tries + 1):
        left = max(10 if STOP_AT[0] else 1, int((end - time.time()) / (2 if i == 1 and tries > 1 else 1)))   # half kept for the retry
        try:
            p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8', timeout=left)
            out, rc, hung = ((p.stdout or '') + (p.stderr or '')).strip(), p.returncode, False
        except subprocess.TimeoutExpired:
            out, rc, hung, hangs = f'error: timed out after {left} s', -1, True, hangs + 1
        if not rc or i >= tries or hangs > 1 or not (hung or TRANSIENT.search(out)) or end - time.time() < delay + 5:
            break
        time.sleep(delay)
        delay *= 3
    if check and hung:
        raise SystemExit(f'timed out after {sec} s: {" ".join(str(c) for c in cmd[-4:])[:120]}')
    if check and rc:
        raise SystemExit(f'failed (exit {rc}): {" ".join(str(c) for c in cmd[-4:])[:120]}\n{out[-600:]}')
    if rc:   # never silent: the caller's own error then has the cause above it
        print(f'[cli] {os.path.basename(str(cmd[0]))} {" ".join(str(c) for c in cmd[1:3])[:60]}: exit {rc}: {out[-400:]}', file=sys.stderr)
    return out


def _json(out):
    """The first JSON value (CLIs may print notices around it)."""
    starts = [i for i in (out.find('{'), out.find('[')) if i >= 0]
    try:
        return json.JSONDecoder().raw_decode(out[min(starts):])[0] if starts else json.loads(out)
    except Exception:
        return {'raw': out}


def _text(arg):
    return open(arg, encoding='utf-8').read() if os.path.isfile(arg) else arg


def _body(arg):
    """A file's text, or multi-line text; a missing file is an error, never the body."""
    if os.path.isfile(arg) or '\n' in arg:
        return _text(arg)
    raise SystemExit(f'file not found: {arg} - write it first (nothing was created)')


# ---- tracker: crafty.py tracker
DEV = os.path.join(KIT, 'crafty.py')
PY = [sys.executable or 'python', '-X', 'utf8']   # kit entries run in a child python
TRACKER_TYPE = (os.environ.get('KIT_TRACKER_TYPE') or (CFG.get('tracker') or {}).get('type') or 'none').lower()


def _tracker(*args):
    """crafty.py tracker <verb>; long texts go via a temp file."""
    tmp = []
    try:
        argv = []
        for x in args:
            x = str(x)
            if (len(x) > 200 or '\n' in x) and (not argv or argv[-1] != '-Name'):   # a name stays an argument
                fd, p = tempfile.mkstemp(suffix='.md')
                with os.fdopen(fd, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(x)
                tmp.append(p)
                x = p
            argv.append(x)
        w = bool(argv) and argv[0] in ('status', 'comment', 'describe', 'create', 'rename', 'parent', 'attach', 'update')
        return _run([*PY, DEV, 'tracker', *argv], check=w, write=w)
    finally:
        for p in tmp:
            with contextlib.suppress(OSError):
                os.remove(p)


def task(tid):
    """{id, name, status, url, parent, assignees[], subtasks[{id,name,status,url}], list, description}; a failed read: {'raw': why}"""
    t = _json(_tracker('view', tid, '-Full'))   # -Full: the whole task dict; the default summary would drop description and subtask urls
    if not t.get('id') and AUTH_FAIL.search(view_why(t)):   # one retry: a token refresh or a blip (_run retries only transient errors)
        t = _json(_tracker('view', tid, '-Full'))
    return t


AUTH_FAIL = re.compile(r'(?i)\b40[13]\b|unauthori[sz]ed|forbidden|not authorized')


def view_why(t):
    """A failed read's reason: plain-text output or a JSON error body ({err | error | message})."""
    return '' if t.get('id') else str(t.get('raw') or t.get('err') or t.get('error') or t.get('message') or '').strip()


def view_failed(tid, t):
    """One line for an unreadable tracker task (the error's first line), else ''."""
    return '' if t.get('id') else f'tracker view {tid} failed ({(view_why(t) or "no output").splitlines()[0][:160]})'



def prose(kind, text, tool=None):
    """Print kitbag.py prose findings for a text about to be published; never truncates."""
    tool = tool or os.path.join(KIT_DIR, 'kitlib', 'bossy', 'kitbag.py')
    try:
        r = subprocess.run([sys.executable, '-X', 'utf8', tool, 'prose', '--kind', kind, '-', '--json'], input=text, capture_output=True,
            text=True, encoding='utf-8', timeout=30)
        found = json.loads(r.stdout).get('findings', [])
    except (ValueError, OSError, subprocess.SubprocessError):   # tool path or call failed: same check in-process, never unchecked
        try:
            from kitbag import writing_standards, prose_check
            kinds, banned = writing_standards(KIT_DIR)
            found = prose_check(kind, text, kinds[kind], banned) if kind in kinds else []
        except Exception as e:
            print(f'[prose] {kind} UNCHECKED ({e}): run python -X utf8 {os.path.join(KIT_DIR, "kitlib", "bossy", "kitbag.py")} prose --kind {kind} <file>', file=sys.stderr)
            return []
    for f in found:
        print(f'[prose] {kind}: {f} (templates.md "Writing standards": rewrite, nothing was cut)', file=sys.stderr)
    return found


PROSE_OK = CODE_OK = OVERRIDE = NO_DOCS = SCOPE = SCOPE_OK = QUALITY_OK = ''   # CLI flags (the docstring)
def vendor():
    """The tracker vendor's built-in vocabulary (vocab.json trackers.<tracker.type>)."""
    return (VOCAB.get('trackers') or {}).get(TRACKER_TYPE) or {}


TAG = cfg('tracker.branchTag') or vendor().get('branchTag') or ''


def untag(tid):
    """A task id without the branch tag: state, tracking and rendered file keys carry none."""
    return tid[len(TAG):] if tid and TAG and tid.startswith(TAG) else tid


def branch_rx():
    """_kit.tracker.task_tag_rx: tracker.branchRx, else branchTag, else the vendor's branchRx / idPattern ('' = none); group id."""
    v = vendor()
    rx = cfg('tracker.branchRx') or (rf'(?i){re.escape(TAG)}(?<id>[A-Za-z0-9]+)' if TAG else v.get('branchRx') or
                                     (rf'(?<![A-Za-z0-9])(?<id>{v["idPattern"]})(?![A-Za-z0-9])' if v.get('idPattern') else ''))
    return py_rx(rx)


def statuses():
    """Logical status -> board names: vocab.json statuses, tracker.statuses per key (a name or a list; null = off: [])."""
    out = {k: list(v) if isinstance(v, list) else [v] for k, v in (VOCAB.get('statuses') or {}).items()}
    for k, v in ((CFG.get('tracker') or {}).get('statuses') or {}).items():
        out[k] = [str(n) for n in (v if isinstance(v, list) else [v]) if n not in (None, '')]
    return out


def prior_gate(task, repo, what):
    """Check before create (crafty.py prior; _kit.tracker.assert_prior: the same gate): prior ran within prior.validHours,
    nothing for this repo (or a duplicate task); the task's own tagged work (wave branches, commits, MRs): INFO; --override passes, logged."""
    if not task:
        return
    p = (state_read(task_file(task)) or {}).get('prior') or {}
    try:   # validUntil: crafty.py prior stores it (prior.validHours)
        fresh = datetime.now().astimezone() < datetime.fromisoformat(p['validUntil']).astimezone()
    except (KeyError, TypeError, ValueError):
        fresh = False
    if not fresh and not OVERRIDE:
        raise SystemExit(f'{what} refused: run crafty.py prior -Task {task} first (check before create)')
    leaf = lambda r: re.split(r'[\\/]', r or '')[-1]
    hit, paired, known = [], [], (read_tracking().get('tasks') or {})
    for f in p.get('found') or []:
        if not isinstance(f, dict) or f.get('kind') in (None, '', 'doc', 'qa') or (f.get('kind') == 'task' and f.get('ref') in known):
            continue   # a tracked task is known work (a sibling), never an unseen duplicate
        if f.get('kind') != 'task' and f.get('repo') and f.get('tagged'):   # carries the task id: a sibling wave branch's work
            paired.append(f)
        elif f.get('kind') == 'task' or not f.get('repo') or (leaf(repo) in (leaf(f['repo']), leaf(f.get('proj'))) if repo else True):
            hit.append(f)
    if OVERRIDE:   # matched: absent = no fresh prior (unknown hits)
        kitlog('calls', 'prior-override', {'task': task, 'what': what, 'reason': OVERRIDE,
                                           **({'matched': [{'kind': h.get('kind'), 'ref': h.get('ref'), 'tagged': bool(h.get('tagged'))} for h in hit]} if fresh else {})})
        return
    for f in paired:
        print(f"INFO {what}: paired {f.get('kind')} {f.get('ref')} (task {task}: its own work)", file=sys.stderr)
    if hit:
        kitlog('calls', 'prior-refused', {'task': task, 'what': what, 'found': f"{hit[0].get('kind')} {hit[0].get('ref')}"})
        raise SystemExit(f"{what} refused: already exists: {'; '.join(f'{h.get("kind")} {h.get("ref")} {h.get("title")}' for h in hit)}: "
                         f"reuse it (a task: extend it with crafty.py tracker scope -Task <id> -Add '<item>'), or --override '<reason>'")


def doc_prior(key):
    """doc --key <task>:testing-*: the prior-work gate on the first publish; the task's own published doc updates in place
    (5 --override past a duplicate-task refusal, 2026-11-22)."""
    if _pub_read(key).get('url'):
        print(f'INFO devtools.py doc --key {key}: updates its published doc in place (no prior-work gate)', file=sys.stderr)
    else:
        prior_gate(key.rpartition(':')[0], '', f'devtools.py doc --key {key}')


def task_of_branch(branch):
    rx = branch_rx()
    m = re.search(rx, branch or '') if rx else None
    return (m.group('id') if 'id' in m.re.groupindex else m.group(1 if m.re.groups else 0)) if m else ''


def prose_limits(kind):
    """'<kind>: <format> · limits <limits>' from templates.md "Writing standards" ('' when unknown)."""
    try:
        from kitbag import writing_standards
        s = writing_standards(KIT_DIR)[0].get(kind) or {}
    except Exception:   # a broken standards table must not block a write that passes
        return ''
    return f'{kind}: {s.get("format") or "-"} · limits {s.get("limits") or "-"}' if s else ''


def prose_width(kind):
    """A kind's line width (`<N>ch`, templates.md "Writing standards"); 130 when the table names none."""
    m = re.search(r'(?<![\w:])(\d+)ch\b', prose_limits(kind))
    return int(m.group(1)) if m else 130


def doc_section_gaps(kind, body):
    """A doc kind's listed `##` sections (templates.md "Writing standards"): missing, out of order, empty or a bare 'none' -> findings."""
    try:
        from kitbag import writing_standards, section_gaps, prose_parts
        spec = writing_standards(KIT_DIR)[0].get({'brief': 'wave-brief'}.get(kind, kind))
    except Exception:   # a broken standards table must not block a publish that passes
        return []
    return section_gaps(spec, prose_parts(body)[1]) if spec else []


def _title_example():
    """A filled MR title made by the real renderer (render_title: mrTitleFormat, else a keyed task's [KEY] form, else mr-title.json); the key is passed in: no tracker lookup."""
    return render_title({'type': 'fix', 'scope': 'web', 'change': 'save the order', 'task': 'T123', 'code': 'T123', 'repo': 'web', 'key': 'ORD-1' if naming_on() else ''})


def prose_gate(kind, text):
    """prose() before a write: over a limit -> exit 1 before anything is written, unless --prose-ok; code (docs.<kind>.code)
    only with --code-ok (the owner's explicit "paste it in", logged)."""
    found = prose(kind, text)
    if CODE_OK and any(f.startswith('code ') for f in found):
        kitlog('calls', 'code-override', {'kind': kind, 'why': CODE_OK})
    found = [f for f in found if not (CODE_OK and f.startswith('code ')) and not (PROSE_OK and not f.startswith('code '))]
    if found:
        lim = prose_limits(kind)   # the rendered text, not the agent's file, is what failed
        print(f'[prose] {kind} as checked ({len(text.split())} words, {len(text)} chars):\n{text[:4000]}', file=sys.stderr)
        secs = re.split(r'(?m)^## +', text)[1:]   # per field next to the limits
        if secs:
            mk = r'(?m)^\s*(?:[-*]|\d+\.)\s'
            cnt = lambda b: f'{len(re.sub(mk, "", b).split())}w {len(re.findall(mk, b))}b'
            print(f'[prose] {kind} per section ({lim or "limits: templates.md"}): '
                  + ' · '.join(f'{s.split(chr(10), 1)[0].strip()} {cnt(s.split(chr(10), 1)[1] if chr(10) in s else "")}' for s in secs), file=sys.stderr)
        raise SystemExit(f'[prose] {kind} refused: {" | ".join(found[:3])}{f" (+{len(found) - 3} above)" if len(found) > 3 else ""}; limits: {lim or "templates.md Writing standards"}; rewrite (same facts),'   # the last line is all a caller sees
                         ' or pass --prose-ok "<why>" for a format the brief fixes' + (f'; example: {_title_example()}' if kind == 'mr-title' else '') + ('; code: link the repo file or attach it, --code-ok "<owner\'s words>" only on their explicit ask' if any(f.startswith('code ') for f in found) else '') + '. Nothing was written.')
    return found



def set_status(tid, status):
    """status: logical (tracker.statuses) or the tracker's own name."""
    return _tracker('status', tid, status)


# ---- process: gates + testing docs (crafty lib/process_gates.py is the twin; configuration.md process)
def docs():
    """process.docs (an empty list = none), else vocab.json docs, minus those a docs step switch turns off (steps.docs.*) -> [{key, label, mrLabel, linkRx, headerRx, required}]."""
    pc, off = CFG.get('process') if isinstance(CFG.get('process'), dict) else {}, off_under('steps.docs.', cfg=CFG)
    out = []
    for d in (pc['docs'] if 'docs' in pc else VOCAB.get('docs')) or []:
        if isinstance(d, dict) and d.get('key') and d.get('label') and d['key'] not in off:
            out.append({'key': d['key'], 'label': d['label'], 'mrLabel': d.get('mrLabel') or d['label'], 'linkRx': d.get('linkRx') or re.escape(d['label']),
                        'headerRx': py_rx(d.get('headerRx') or ''), 'required': d.get('required') is not False,
                        'columns': [str(c) for c in d.get('columns') or []], 'urlOnly': bool(d.get('urlOnly'))})
    return out


def human_head():
    """The human testing doc's columns: process.docs[testing-doc].columns (with '#' and 'Result'), else HUMAN_HEAD."""
    cols = next((d['columns'] for d in docs() if d['key'] == 'testing-doc' and d['columns']), [])
    return cols if '#' in cols and 'Result' in cols else HUMAN_HEAD


def need_docs():
    """The required process doc keys (unset: the vocab pair testing-doc + testing-ai; [] = none)."""
    return {d['key'] for d in docs() if d['required']}


def _label_alts():
    """Every doc label (+ mrLabel) as one regex alternation, longest first ('' when no docs); a urlOnly doc's label (Spec) only
    when a link follows its colon: a person's own 'Spec: ...' line stays."""
    link = r'(?=(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*(?:\[open\]|https?://|[A-Za-z]:[\\/]))'
    return '|'.join(sorted({re.escape(x) + (link if d.get('urlOnly') else '') for d in docs() for x in (d['label'], d['mrLabel'])}, key=len, reverse=True))


def gate_how(gate):
    """steps.policy.gates.<gate>: '' (unset: pass) | builtin:<name> | a command line; an inline builtin writes its doc lines
    whatever steps.dev.gate.<gate> says: gate_fail decides whether a gap refuses."""
    return str(cfg(f'steps.policy.gates.{gate}', '') or '').strip()


BUILTIN_GATES = {}   # adapter kind process-gate: builtin name -> {gate: fn(payload) -> (ok, why)}


def gate_mode(gate):
    """steps.dev.gate.<gate>: block | warn | off (the shared step resolver over this run's CFG); a builtin run inline asks it too."""
    pol = step(f'steps.dev.gate.{gate}', CFG)
    return pol if pol in ('block', 'warn') else 'off'


def gate_fail(gate, why):
    """A failed inline gate: block -> why (the caller refuses), warn -> '' after a WARNING line, off -> ''."""
    if gate_mode(gate) == 'warn':
        print(f'WARNING (steps.dev.gate.{gate} warn): {why}', file=sys.stderr)
        return ''
    return why if gate_mode(gate) == 'block' else ''


def process_gate(gate, payload):
    """Evaluate process gate gate against payload -> (ok, why, how) under steps.dev.gate.<gate> (block | warn | off)."""
    pol = gate_mode(gate)
    ok, why, how = (True, f'steps.dev.gate.{gate} off', 'off') if pol == 'off' else _gate_run(gate, payload)
    return (True, f'WARN (steps.dev.gate.{gate} warn): {why}', how) if not ok and pol == 'warn' else (ok, why, how)


def _gate_run(gate, payload):
    """unset = pass; builtin:<name>; else the command, payload JSON on stdin (exit 0 = pass, stdout = why); callables: built-ins only."""
    how = gate_how(gate)
    if not how:
        return True, '', 'none'
    m = re.match(r'^builtin:([\w-]+)$', how)
    if m:
        fn = (BUILTIN_GATES.get(m.group(1)) or {}).get(gate)
        if not fn:
            return False, f'steps.policy.gates.{gate} = {how}: no such built-in for this gate in devtools.py', how
        ok, why = fn(payload)
        return bool(ok), str(why or ''), how
    argv = [a or b or c for a, b, c in re.findall(r'"([^"]*)"|\'([^\']*)\'|(\S+)', how)]
    exe = shutil.which(argv[0]) or argv[0]
    try:
        r = subprocess.run([exe] + argv[1:], input=json.dumps({**{k: v for k, v in payload.items() if not callable(v)}, 'gate': gate}, default=str),
                           capture_output=True, text=True, encoding='utf-8', timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f'steps.policy.gates.{gate} hook failed: {e}', how
    out = (r.stdout or '').strip()
    return r.returncode == 0, out or ('' if r.returncode == 0 else f'steps.policy.gates.{gate} hook exit {r.returncode}: {(r.stderr or "").strip()[:300]}'), how


def link_line_rx():
    """A description's doc-link line (any process doc label, the old 'Testing goals (AI)' too) and the blank lines after it."""
    alts = '|'.join(x for x in (_label_alts(), r'Testing goals \(AI\)') if x)
    return re.compile(r'(?im)^[ \t]*(\*\*)?(' + alts + r')(\*\*)?[ \t]*:[^\n]*\n?(?:[ \t]*\n)*')


def links_block(desc, *urls):
    """The description with one fixed links block on top (bold labels, web links as [open](url)); every older doc-link line removed.
    urls: one {doc key: url} dict, or urls in process.docs order (human, AI by default)."""
    md = lambda u: f'[open]({u})' if re.match(r'https?://\S+$', u or '') else u
    dk = docs()
    by = urls[0] if len(urls) == 1 and isinstance(urls[0], dict) else {d['key']: u for d, u in zip(dk, urls)}
    head = ''.join(f'**{d["label"]}:** {md(by[d["key"]])}\n\n' for d in dk if by.get(d['key']))
    return head + link_line_rx().sub('', desc or '').lstrip()   # a blank line: Markdown joins adjacent lines


def _doc_url(tid, kind, doc, check=False):
    """A file -> published by key <task>:<kind> (same doc every round); a URL -> remembered as that key's link (another key's
    published doc, a [Bug] task's fixing task: linked only). check: the refusals only, no write."""
    key = f'{tid}:{kind}'
    if os.path.isfile(doc):
        if check:
            return publish_gates(key, doc, quality_line(open(doc, encoding='utf-8').read(), kind), quiet=True)
        return publish(key, os.path.splitext(os.path.basename(doc))[0], doc)
    if not re.match(r'https?://', doc):
        raise SystemExit(f'{kind} {doc!r}: neither a file nor a URL')
    rec = _pub_read(key)
    if rec.get('url') and rec['url'] != doc:   # a second link would move the next publish (and its history) to another doc
        raise SystemExit(f'finish {tid}: {kind} already is {rec["url"]}; pass the file (it updates that doc, rounds kept), not {doc}. Nothing was written.')
    if not check and _pub_key_of(doc) in ('', key):
        _pub_update(key, url=doc)
    return doc


def _pub_key_of(url):
    """The key whose published record (a round at least) holds url (a hosted doc: its id, so '/edit?tab=t.0' matches), '' when none."""
    did = (re.search(r'/d/([\w-]+)', url) or [None, ''])[1]   # relayout's rule
    return next((r['key'] for r in (state_read(p) or {} for p in glob.glob(os.path.join(kit_path('published', create=True), '*.json')))
                 if r.get('key') and r.get('rounds') and (r.get('url') == url or did and f'/d/{did}/' in str(r.get('url') or '') + '/')), '')


def _finish_strict(p):
    """builtin:testingDocs for finish: each required process doc given (testing-doc: the guide, testing-ai: --ai), the local
    loop PASS (no guide file), the AI doc's case gaps."""
    tid, guide, ai = p['task'], p.get('guide'), p.get('ai')
    if not ai and 'testing-ai' in need_docs():
        return False, 'no AI testing doc (--ai <ai.md|url>, templates.md "Test cases"); process.docs requires it on every task'
    if not guide and 'testing-doc' in need_docs():
        return False, 'no human testing doc (finish <task> <testing.md|url> ...); process.docs requires it on every task'
    if not (guide and os.path.isfile(guide)):   # a URL or no human doc: the local-loop gate still holds
        ok, ev = local_pass(tid)
        if not ok and loop_gate(f'finish {tid}', ev):
            return False, f'the local test loop is {"at " + repr(ev) if ev else "not recorded"}, not PASS (crafty.py checkpoint -Step loop -Item {tid} -Evidence "round <n> PASS")'
    t, ts = p['t'], p['ts']
    rd = lambda f: open(f, encoding='utf-8').read()
    url_key = lambda u, kind: (_pub_key_of(u) if u and not os.path.isfile(u) else '') or f'{tid}:{kind}'   # a parent's doc (area subtask): its own rounds
    ak, hk = url_key(ai, 'testing-ai'), url_key(guide, 'testing-doc')
    rounds = _pub_read(ak).get('rounds') or []
    if not ai and 'testing-ai' in off_under('steps.docs.', cfg=CFG):   # AI doc off: the doc given, else the task's latest rendered one, never a stale published round
        ai = next((f for f in (p.get('ai_src'), os.path.join(kit_path('docs'), re.sub(r'[^\w.-]+', '_', f'{tid}-ai') + '.md')) if f and os.path.isfile(f)), None)
    ai_md = rd(ai) if os.path.isfile(ai or '') else ((rounds or [{}])[-1].get('body') or '' if ai or 'testing-ai' not in off_under('steps.docs.', cfg=CFG) else '')
    own = rounds[:-1] if rounds and rounds[-1].get('body') == ai_md else rounds   # the newest round, already published, is the caller's
    gaps = case_gaps(ai_md, rd(guide) if os.path.isfile(guide or '') else None, own_part(t.get('description') or '', t.get('name') or ''), [r['body'] for r in own],
                     f'finish {tid}', [r['body'] for r in _pub_read(hk).get('rounds') or []], tid,
                     {str(e.get('id')) for e in (ts.get('cases') or {}).get('checks') or []
                      if isinstance(e, dict) and e.get('by') and me_agent() and e['by'] != me_agent()}) if ai_md.strip() else []
    hd = rd(guide) if os.path.isfile(guide or '') else ((_pub_read(hk).get('rounds') or [{}])[-1].get('body') or '')
    if (q := ai_doc_gaps(ai_md, hd, tid)) and not quality_waived(f'finish {tid}', q):
        gaps += q
    return (False, '; '.join(gaps) + '. Fix the AI doc (run the cases), then finish again') if gaps else (True, '')


def bug_twins(tid, ts):
    """Bug tasks fixed by tid's MRs: tracked with only MRs of tid, or named in tid's cases 'tasks' row; a bug kind prefix name only."""
    tr = read_tracking().get('tasks') or {}
    mine = {_norm_ref(r) for r in (tr.get(tid) or {}).get('mrs') or []} - {None}
    by_mrs = [o for o, x in tr.items() if o != tid and (s := {_norm_ref(r) for r in (x or {}).get('mrs') or []} - {None}) and s <= mine]
    named = [w for w in re.findall(r'\b[\w-]*\d[\w-]*\b', str((ts.get('cases') or {}).get('tasks') or '')) if w != tid]
    bp = bug_prefix()
    out = []
    for o in dict.fromkeys(by_mrs + named):
        x = task(o)
        if why := view_failed(o, x):   # tid itself read fine (auth works): the word is no task id here
            print(f'[finish] {why}: skipped' + (f'; tracker auth works ({tid} read), so {o} is no task id: the cases "tasks" row names tracker task ids only'
                  if AUTH_FAIL.search(view_why(x)) else f'; if {o} is a [Bug] task this fixes, add its doc links by hand'), file=sys.stderr)
        elif str(x.get('name') or '').startswith(bp) or 'bug' in [str(t).lower() for t in x.get('tags') or []]:   # keyed: the kind is a tag
            out.append(x)
    return out


def area_docs(tid, t, ts, ai, guide):
    """An area subtask with no goals doc of its own: its spec's docs (tracker update -Spec, set by the coordinator), else its
    parent's published ones, and the parent's cases spec for the proof gates -> (ai, guide, ts)."""
    par = str(t.get('parent') or '')
    if (ts.get('cases') or {}).get('checks') or not par:
        return ai, guide, ts
    sd, pk = (ts.get('spec') or {}).get('docs') or {}, untag(par)
    ai = ai or sd.get('testing-ai') or sd.get('ai') or _pub_read(f'{pk}:testing-ai').get('url')
    guide = guide or sd.get('testing-doc') or sd.get('human') or _pub_read(f'{pk}:testing-doc').get('url')
    pc = (state_read(task_file(pk)) or {}).get('cases') or {}
    return ai, guide, ({**ts, 'cases': pc} if pc.get('checks') else ts)


def _newest_doc(tid, kind, ck, doc):
    """finish: the task's own published doc named by URL (or by default) while its cases spec renders a different text -> the
    rendered file (the newest round), not the stale published one; any other doc, no spec or a spec gap -> doc as given."""
    sk = untag(tid)   # state and rendered files carry no tag
    if not doc or os.path.isfile(doc) or not (state_read(task_file(sk)) or {}).get('cases') \
            or _pub_read(f'{tid}:{kind}').get('url') != doc or kind not in {d['key'] for d in docs()}:
        return doc
    rd = (_pub_read(f'{tid}:{kind}').get('rounds') or [{}])[-1]
    rp = os.path.join(kit_path('docs'), re.sub(r'[^\w.-]+', '_', f'{sk}-{ck}') + '.md')
    if rd.get('src') != os.path.normcase(os.path.abspath(rp)):   # a hand-written (or unmarked older) round: as given
        return doc
    sf = task_file(sk)
    if os.path.isfile(sf) and os.path.getmtime(sf) <= float(rd.get('seq') or 0):   # the spec is no newer than the round: nothing newer to read
        return doc
    try:
        path = cases_file(sk, ck)
    except SystemExit as e:
        print(f'[finish] {tid}: {kind} not re-rendered from the cases spec ({e}); the published round is gated', file=sys.stderr)
        return doc
    last = (rd.get('body') or '').strip()
    txt = open(path, encoding='utf-8').read()
    if txt.strip() == last or quality_line(txt, kind).strip() == last:
        return doc
    print(f'[finish] {tid}: {kind} differs from its cases spec: the rendered {path} is gated and published (newest round)', file=sys.stderr)
    return path


def finish(tid, guide, status='review', ai=None, ai_src=None):
    """The docs given (human, AI; steps.policy.gates.finish builtin:testingDocs: the required process.docs) published by key, the
    description's links block, status (never backwards). guide '-' = none."""
    ai_src, ai = ai_src or ai, ai or _pub_read(f'{tid}:testing-ai').get('url')
    t, ts = task(tid), state_read(task_file(untag(tid))) or {}   # state keys carry no tag
    if why := view_failed(tid, t):   # was a silent skip of the links block
        raise SystemExit(f'finish {tid}: {why}; check tracker auth (crafty.py tracker view {tid}; never log in headlessly), then finish again. Nothing was written.')
    ai, guide, ts = area_docs(tid, t, ts, ai, guide)   # '-' stays none: an area subtask's '-' takes no parent doc
    off = off_under('steps.docs.', cfg=CFG)   # a stale or parent doc of a kind its docs step switch turns off: never gated, published or linked
    ai, guide = (None if 'testing-ai' in off else ai), (None if 'testing-doc' in off else guide)
    guide = None if guide in (None, '', '-') else guide
    ai, guide = _newest_doc(tid, 'testing-ai', 'ai', ai), _newest_doc(tid, 'testing-doc', 'human', guide)
    ok, why, how = process_gate('finish', {'task': tid, 'guide': guide, 'ai': ai, 'ai_src': ai_src, 'status': status, 't': t, 'ts': ts})
    if not ok:
        raise SystemExit(f'finish {tid}: {why}{"" if how.startswith("builtin:") else f" (steps.policy.gates.finish {how})"}. Nothing was written.')
    if gaps := spec_trace_gaps(tid):   # every spec rule is proven by a case (templates.md "Spec")
        raise SystemExit(f'finish {tid}: spec S-id(s) {", ".join(gaps)} have no test case: cases add a check or case with "spec" naming each. Nothing was written.')
    if (sr := spec_rec(tid)).get('data') and not sr.get('retired') and (dg := spec_diagram_gap(sr['data'])):   # owner 2026-11-24: proper diagrams
        raise SystemExit(f'finish {tid}: spec section {dg} has no diagram: spec write a Mermaid diagram (or {{"diagrams": {{"na": "<why>"}}}}). Nothing was written.')
    if guide and not os.path.isfile(guide) and not _pub_read(f'{tid}:testing-doc').get('rounds') and not _pub_key_of(guide) and \
            not quality_waived(f'finish {tid}', [f'testing-doc {guide} was never published by the kit (its gates never ran)']):   # a link route skips no gate
        raise SystemExit(f'finish {tid}: testing-doc {guide} was never published by the kit, so testing.md "Test cases" never judged it: pass the file'
                         ' (finish <task> <testing.md>), or --quality-ok "<why; who checks it>" (logged). Nothing was written.')
    if ai and not os.path.isfile(ai) and not _pub_read(f'{tid}:testing-ai').get('rounds') and not _pub_key_of(ai) and \
            not quality_waived(f'finish {tid}', [f'testing-ai {ai} was never published by the kit (its gates never ran)']):
        raise SystemExit(f'finish {tid}: testing-ai {ai} was never published by the kit: pass the file (--ai <ai.md>), or --quality-ok'
                         ' "<why; who checks it>" (logged). Nothing was written.')
    for kind, doc in (('testing-ai', ai), ('testing-doc', guide)):   # both docs' gates before any write: a refusal publishes nothing
        if doc:
            _doc_url(tid, kind, doc, check=True)
    ai_url = _doc_url(tid, 'testing-ai', ai) if ai else ''
    guide_url = _doc_url(tid, 'testing-doc', guide) if guide else ''
    md = t.get('description') or ''
    new = links_block(md, {**spec_link(tid), 'testing-doc': guide_url, 'testing-ai': ai_url})   # the Spec line stays
    given = {k: u for k, u in (('testing-doc', guide_url), ('testing-ai', ai_url)) if u}   # by doc key
    web, po = {k: u for k, u in given.items() if re.match(r'https?://', u)}, ({'proseOk': PROSE_OK} if PROSE_OK else {})
    spec_docs = lambda i: _tracker('update', i, '-Spec', json.dumps({'docs': web, **po}) + '\n') if web else None   # \n: via a file, quotes kept
    # failed lookup: describing would wipe the description
    if ts.get('spec'):   # a spec-rendered task refuses describe: web links go into its spec, docs off or local files: no write
        spec_docs(tid)
        if len(web) < len(given) or not given:
            print(f'[finish] {tid}: rendered from its spec, ' + (f'not a web link: {", ".join(u for u in given.values() if u not in web.values())}' if given else 'no doc link to add'), file=sys.stderr)
    elif t.get('id') and t.get('name') and new != md:
        _tracker('describe', tid, new)
    for o in bug_twins(tid, ts) if given else []:   # its promotion needs the same links (a bug task was stuck unpromoted)
        od = o.get('description') or ''; nd = links_block(od, {**task_doc_links(o['id']), 'testing-doc': guide_url, 'testing-ai': ai_url})
        if (state_read(task_file(o['id'])) or {}).get('spec'):
            spec_docs(o['id'])   # same route as the task itself
        elif nd != od:
            _tracker('describe', o['id'], nd)
        print(f'[finish] {o["id"]}: {tid}\'s testing doc links (fixed by the same MRs)', file=sys.stderr)
    link_mrs(tid)   # after the describe above: the MR line joins the doc lines
    mst, read_ok = [], True
    if gate_how('mrBody') == 'builtin:testingDocs' and need_docs():   # lines always written; steps.dev.gate.mrBody: whether a gap refuses
        try:   # after the tracker writes: a host error must not fail finish
            for ref in refresh_mr_docs(tid, states=mst):
                print(f'[finish] {ref}: testing doc lines written', file=sys.stderr)
        except Exception as e:
            read_ok = False
            print(f'[finish] {tid}: MR testing doc lines not written ({e}): devtools.py merge writes them, or devtools.py mr', file=sys.stderr)
        for ref, st, ok in mst:   # each MR with its tester guide state; no MR tracked = a no-MR outcome
            print(f'[finish] MR {ref} ({st}): tester guide {"linked" if ok else "MISSING"}', file=sys.stderr)
        if read_ok and not mst:
            print(f'[finish] {tid}: no MR tracked (bossy.py track add -Task {tid} -Mrs <repo>!<n> before merge)', file=sys.stderr)
        if (miss := [ref for ref, st, ok in mst if not ok and st == 'opened']) and \
                (no := gate_fail('mrBody', f'open MR(s) {", ".join(miss)} have no tester guide line after the update (a doc not published, or the host refused it)')):
            raise SystemExit(f'finish {tid}: {no}: add the testing doc lines (devtools.py mr), then finish again. The docs are written; the status was not moved.')
    cs = statuses()   # the same list _kit reads
    past = [str(n).lower() for k in ('promoted', 'inTest', 'closed') for n in cs.get(k) or []]
    if str(t.get('status', '')).strip().lower() in past:   # a fix round after the merge: links and comment only
        print(f'[finish] {tid} is {t.get("status")}: status kept (never backwards)', file=sys.stderr)
    else:
        try:
            set_status(tid, status)
        except SystemExit as e:   # a parent with open subtasks: SKIPPED, docs stand
            if 'SKIPPED' not in str(e):
                raise
            print(f'[finish] {tid}: status kept: {str(e).split("SKIPPED:", 1)[1].strip().splitlines()[0]}', file=sys.stderr)
    tid = untag(tid)   # tracking keys carry no tag
    track_now(tid)   # merged MRs waited on these links


def track_now(tid):
    """bossy.py track run -Task for an open tracked task: promoted now (all merged, docs linked), not on a supervise sweep."""
    if tid and not (((read_tracking().get('tasks') or {}).get(tid) or {'done': 1}).get('done')):
        print(_run([*PY, os.path.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py'), 'track', 'run', '-Task', tid], write=True, sec=180), file=sys.stderr)


def link_mrs(tid):
    """bossy.py track links -Task -Apply: the task's tracked MRs into its description's links block (any tracker; no MR tracked: nothing)."""
    tid = untag(tid)   # tracking keys carry no tag
    if tid and ((read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs'):
        if out := _run([*PY, os.path.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py'), 'track', 'links', '-Task', tid, '-Apply'], write=True, sec=120):
            print(out, file=sys.stderr)


# ---- git host: _kit.host adapters via crafty.py host
GITLAB_HOST = CFG.get('gitHost') or ''   # unset: gitHostType names any origin host (as _kit.host)
GITHUB_HOST = CFG.get('githubHost') or 'github.com'   # arch-ok: github's public host name, not a choice
if CFG.get('gitHost') and not os.environ.get('GITLAB_HOST'):   # else glab api outside a checkout hits gitlab.com
    os.environ['GITLAB_HOST'] = CFG['gitHost']


def host_group():
    """gitHostGroup: the group / owner of short refs <repo>!<iid> (an old gitlabGroup: kitbag.py migrate renames it)."""
    return CFG.get('gitHostGroup') or ''


def mr_word(host=None):
    """The git host's word for a merge request in texts it shows (vocab.json mrWord: MR on GitLab, PR elsewhere)."""
    w = VOCAB.get('mrWord') or {}
    return w.get(host_kind(host if host is not None else GITLAB_HOST)) or w.get('_default') or 'MR'


def host_kind(host):
    """Adapter name of a host (as _kit.host)."""
    # gitHost unset: gitHostType names any origin host
    if CFG.get('gitHostType') and (host == GITLAB_HOST or (not CFG.get('gitHost') and host != GITHUB_HOST)):
        return CFG['gitHostType']
    if host == GITHUB_HOST:
        return 'github'
    return khost.host_kind(host)   # unknown: '' (no vendor guess)


def remote(worktree):
    """(adapter, project path) of the worktree's origin (Azure: org/project/repo)."""
    if not os.path.isdir(worktree):   # git's "fatal: cannot change to" text parsed as a remote -> a wrong project path
        raise SystemExit(f'not a folder: {worktree} (cwd {os.getcwd()}) - pass the worktree path, absolute, not a repo name')
    url = _run(['git', '-C', worktree, 'remote', 'get-url', 'origin'], check=True).strip()
    m = re.match(r'^(?:\w+://)?(?:[^@/\s]+@)?(?:ssh\.)?([^/:\s]+)(?::\d+)?[:/](?:v3/)?(\S+?)(?:\.git)?/?$', url)
    if not m:
        raise SystemExit(f'unsupported remote: {url}')
    return host_kind(m.group(1)), m.group(2).replace('/_git/', '/')


def _host(verb, **a):
    """One git-host / ci verb via crafty.py host; JSON from the last line (ci.log: text); unknown = {'raw': output}."""
    fd, p = tempfile.mkstemp(suffix='.json')
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        json.dump(a, fh)
    try:
        out = _run([*PY, DEV, 'host', verb, '@' + p], write=verb in ('mr.create', 'mr.update', 'mr.merge', 'mr.unauto', 'mr.labels', 'mr.note'))
    finally:
        os.remove(p)
    if verb == 'ci.log':
        return out
    try:
        v = json.loads((out.strip().splitlines() or ['null'])[-1])
    except ValueError:
        v = None
    return {'raw': out} if v is None else v


def _mr_api(host, proj, iid):
    return lambda verb, **a: _host(verb, **{'type': host, 'repo': proj, 'n': str(iid), **a})


def wt_record(worktree, key):
    """A crafty.py wt lease / new record (<git dir>/claude-<key>) as its lines; None when absent."""
    gd = _run(['git', '-C', worktree, 'rev-parse', '--git-dir'])
    f = os.path.join(gd if os.path.isabs(gd) else os.path.join(worktree, gd), f'claude-{key}')
    if os.path.exists(f):
        with open(f, encoding='utf-8-sig') as fh:
            return [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
    return None


# ---- scope: an area's path globs (brief agents[].paths); a diff outside them is refused (crafty lib/scope.py: same rule)
def glob_rx(g):
    """A repo-relative area glob compiled (_kit.paths.glob_rx; case-sensitive like git paths)."""
    return re.compile(_glob_rx(g))


def scope_outside(files, globs):
    """The files no glob matches ([] when there are no globs: no area, no check)."""
    rx = [glob_rx(g) for g in globs if g.strip()]
    return [f for f in files if rx and not any(r.match(f) for r in rx)]


def _json_or_none(line):
    try:
        return json.loads(line)
    except ValueError:
        return None


def merge_scope(given, recorded):
    """merge's area: the recorded globs (the STEP's) plus a given --scope; a hand-cut --scope never narrows it (tidy-17)."""
    return list(dict.fromkeys((scope_of('', given) if given else []) + list(recorded)))


def scope_of(worktree, given='', mr='', log=None, branch=''):
    """Area globs: --scope (comma list), else the worktree's wt lease / new -Scope record when it is on `branch`, else the
    MR's last scope-log area (a deferred merge); [] = no area."""
    on = not branch or _run(['git', '-C', worktree, 'rev-parse', '--abbrev-ref', 'HEAD']).strip() == branch
    if given or (on and (rec := wt_record(worktree, 'scope'))):
        return [g.strip() for g in re.split(r',(?![^{}]*\})', given) if g.strip()] if given else rec
    try:
        lines = open(log or kit_path('scope-log'), encoding='utf-8').read().splitlines() if mr else []
    except OSError:
        lines = []
    areas = [x for x in (_json_or_none(ln) for ln in lines if f'"{mr}"' in ln) if x and x.get('event') == 'area' and x.get('mr') == mr]   # a torn line: skipped
    return list(areas[-1].get('globs') or []) if areas else []


def scope_refusal(files, globs, branch, ref='', what='mr'):
    """'' when the files stay in the area or --scope-ok names a person's scope word for this branch / MR; else the refusal."""
    out = scope_outside(files, globs)
    if not out:
        return ''
    # --scope-ok <id>, else a scope word recorded for this branch / MR
    orch = os.path.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py')
    for k in [['-Item', branch]] + ([['-Mrs', ref]] if ref else []):
        word = _run([*PY, orch, 'decide', 'check', *(['-Id', SCOPE_OK] if SCOPE_OK else []), '-Gate', 'scope', '-MaxHours', str(int(kit_param('decide.scopeWordHours'))), *k], write=False)
        if word.startswith('WORD '):
            kitlog('calls', 'scope-override', {'what': what, 'branch': branch, 'mr': ref, 'decision': SCOPE_OK or (word.split() + ['', ''])[1], 'outside': out[:20]})
            return ''
    return (f'{what} refused: {len(out)} file(s) outside the area ({", ".join(globs)}): {", ".join(out[:12])}{" ..." if len(out) > 12 else ""}.'
            f' Revert them (a product bug in a test-only area: pin today\'s behaviour, decide ask); an owner-approved exception:'
            f' bossy.py decide record -Gate scope -Item {branch} ..., then --scope-ok <id>')


def scope_note(url, globs, branch):
    """The MR's area in the durable scope log: deploy plan and supervise compare its merged diff with it."""
    m = re.search(rf'([^/]+)/{khost.MR_SEG_RX}/(\d+)', url or '')
    if globs and m:
        kitlog('scope-log', 'area', {'mr': f'{m.group(1)}!{m.group(2)}', 'url': url, 'branch': branch, 'globs': globs})


def mr_scope_ok(worktree):
    """mr <wt> --scope-ok <id>: the branch's open MR checked against its area again with a person's scope word; title and body stay."""
    host, proj = remote(worktree)
    src = _run(['git', '-C', worktree, 'rev-parse', '--abbrev-ref', 'HEAD']).strip()
    ex = _host('mr.list', type=host, repo=proj, state='opened', source_branch=src)
    old = next((x for x in ex if isinstance(x, dict) and x.get('web_url')), None) if isinstance(ex, list) else None
    if not old:
        raise SystemExit(f'mr --scope-ok: no open MR from {src}: devtools.py mr {worktree} --spec <mr.json> --scope-ok {SCOPE_OK}')
    tgt = old.get('target_branch') or target_of(worktree) or 'main'
    globs = scope_of(worktree, SCOPE, f'{proj.rsplit("/", 1)[-1]}!{old.get("iid") or old.get("number") or ""}')
    if globs and (no := scope_refusal(changed_files(worktree, tgt), globs, src)):
        raise SystemExit(no)
    scope_note(old['web_url'], globs, src)
    return f'{old["web_url"]}: scope ok ({SCOPE_OK}; area {", ".join(globs) or "none recorded"})'


def changed_files(worktree, base):
    """The branch's changed paths since it left origin/<base> (unquoted: a non-ASCII name stays as written)."""
    return _run(['git', '-C', worktree, '-c', 'core.quotepath=false', 'diff', '--name-only', f'origin/{base}...HEAD']).splitlines()


def resolve_target(r, paths):
    """repos[].targets [{branch, paths}]: the main line of the touched paths (unmatched: repos[].target); two lines: refused."""
    hit = sorted({next((t['branch'] for t in r.get('targets') or [] if any(fnmatch.fnmatchcase(p.lower().replace(chr(92), '/'), g.lower()) for g in t.get('paths') or [])), None) for p in paths} - {None})
    if len(hit) > 1:
        raise SystemExit(f"main lines: this change touches {' and '.join(hit)}: split it per main line")
    return hit[0] if hit else r.get('target')


def target_of(worktree):
    """MR target: the worktree's record (crafty.py wt lease / new), else kit.local.json repos[].target, else origin/HEAD.
    A fallback is printed (stderr) with its source; None when all three are missing."""
    rec = wt_record(worktree, 'target')
    if rec is not None:
        return (rec or [None])[0]
    # repos[]: checkout = this main checkout, or name/alias = remote repo name
    common = _run(['git', '-C', worktree, 'rev-parse', '--path-format=absolute', '--git-common-dir'])
    main = os.path.normcase(os.path.dirname(os.path.normpath(common))) if os.path.isdir(common) else ''
    try:
        name = remote(worktree)[1].rsplit('/', 1)[-1].lower()
    except SystemExit:
        name = ''
    for r in CFG.get('repos') or []:
        if not isinstance(r, dict) or not r.get('target'):
            continue
        co = r.get('checkout') or ''
        same = bool(co and main and os.path.normcase(os.path.abspath(co)) == main)
        names = [str(n).lower() for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n]
        if same or (name and name in names):
            fs = [changed_files(worktree, b) for b in [r['target']] + [t['branch'] for t in r.get('targets') or []]]
            tg = resolve_target(r, min(fs, key=len))   # the line the branch was cut from has the fewest changed files
            print(f"[mr] target {tg} (no wt record; repos[].target(s) of {r.get('name') or co})", file=sys.stderr)
            return tg
    head = _run(['git', '-C', worktree, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD'])
    if head.startswith('origin/') and '\n' not in head:
        print(f'[mr] target {head[7:]} (no wt record, no repos[].target; origin/HEAD)', file=sys.stderr)
        return head[7:]
    return None


# ---- MR: open a merge / pull request
MR_SECTIONS = ('## Summary', '## Changes', '## How tested', '## Risks', '## Links')  # templates.md "MR spec"; render_mr_body writes them (no mr.sections key)
FOOTER = str(cfg('mr.footer', '') or '')   # a line every MR body ends with (default none)


def _verified_gaps(body_md):
    """True when '## How tested' has no 'Not run:' / 'Pure logic:' line."""
    m = re.search(r'^## How tested[^\n]*\n(.*?)(?=^## |\Z)', body_md, re.M | re.S)
    sec = m.group(1) if m else ''
    return bool(m) and not re.search(r'(?im)^\s*[-*|]?\s*(\*\*)?(not run|pure logic)(\*\*)?\s*[:|]', sec)   # a line or a table row


def _how_tested_table(body_md):
    """True when '## How tested' starts with a Markdown table (templates.md "MR spec": | Check | Result |)."""
    return bool(re.search(r'(?m)^## How tested[^\n]*\n\s*\|', body_md))


UI_FILES = re.compile(py_rx(cfg('mr.uiFilesRx', r'\.(html?|s?css|less|sass|tsx|jsx|vue|svelte)$|(^|/)res/layout[^/]*/[^/]+\.xml$')), re.I)


def _ui_line_missing(worktree, tgt, body_md):
    """Changed UI files vs origin/<target> when the body has no 'UI:' line, else []."""
    if re.search(r'(?im)^\s*[-*|]?\s*(\*\*)?UI(\*\*)?\s*[:|]', body_md) or not tgt:
        return []
    return [f for f in changed_files(worktree, tgt) if UI_FILES.search(f.strip())]


def task_link():
    """A tracker task link's fragment in an MR body: tracker.urlFragment, else the vendor's (vocab.json)."""
    return cfg('tracker.urlFragment') or vendor().get('urlFragment') or ''


def doc_label_rx(d):
    return re.compile(r'(?i)^[ \t>*_|-]*' + d['linkRx'] + ':')


def doc_link_rx(d):
    return re.compile(r'(?im)^[ \t>*_|-]*' + d['linkRx'] + r':[ \t*_|]*(\[[^\]\n]*\]\()?(https?://|[A-Za-z]:[\\/])\S')


def with_doc_lines(body, tid):
    """(body, missing): each process doc's "<mrLabel>: <url>" line from <tid>'s published records (a published kind's old line
    replaced), under "## Links" or above the footer; missing = required doc keys with no record; other tasks' lines stay."""
    dk = docs()
    urls = {d['key']: _pub_read(f'{tid}:{d["key"]}').get('url') for d in dk}
    lines = [ln for ln in (body or '').split('\n') if not any(urls[d['key']] and doc_label_rx(d).match(ln) and (urls[d['key']] in ln or not doc_link_rx(d).match(ln)) for d in dk)]
    add = [f'- {d["mrLabel"]}: {urls[d["key"]]}' for d in dk if urls[d['key']]]
    at = next((i + 1 for i, ln in enumerate(lines) if ln.strip() == '## Links'), next((i for i, ln in enumerate(lines) if FOOTER and FOOTER in ln), len(lines)))
    return '\n'.join(lines[:at] + add + lines[at:]) if add else body, [d['key'] for d in dk if d['required'] and not urls[d['key']]]


def _ref_path(host, repo):
    """A tracked ref's repo -> its host path: as is with a '/', gitHostGroup/<repo>, else the origin of repos[] <repo>'s checkout."""
    if '/' in repo:
        return repo
    if host == 'gitlab' and host_group():
        return f"{host_group()}/{repo}"
    co = next((r.get('checkout') for r in CFG.get('repos') or [] if isinstance(r, dict) and repo in [r.get('name')] + list(r.get('aliases') or [])), '')
    return remote(co)[1] if co and os.path.isdir(co) else repo


def refresh_mr_docs(tid, host=None, states=None):
    """The open MRs tracked for <tid> get both doc lines (finish publishes the docs after the MRs opened) -> the refs updated;
    states (a list) gets (ref, MR state, tester guide linked) per tracked MR."""
    host, done = host or host_kind(GITLAB_HOST), []
    need = [d for d in docs() if d['required']]
    for ref in ((read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or []:
        r = _norm_ref(ref)
        path = r and _ref_path(host, r[0])
        m = _host('mr.get', type=host, repo=path, n=r[1]) if r else None
        if not isinstance(m, dict) or not m.get('state'):
            print(f'[mr] {ref}: not readable as {path} ({str(m)[:120]}): add its testing doc lines by hand', file=sys.stderr)
            if states is not None:
                states.append((ref, 'unreadable', False))
            continue
        old = new = str(m.get('description') or m.get('body') or '').replace('\r\n', '\n')
        if m.get('state') == 'opened':
            new = with_doc_lines(old, tid)[0]
            if new != old and isinstance(_host('mr.update', type=host, repo=path, n=r[1], title=m.get('title') or '', body=new), dict):
                done.append(ref)
            else:
                new = old
        if states is not None:
            states.append((ref, m['state'], all(doc_link_rx(d).search(new) for d in need)))
    return done


def mr_create(worktree, title, body_md, tgt=None, check=False):
    """check: the title / body gates only, before the push (no git host call)."""
    if not step_on('steps.dev.mr', cfg=CFG):   # every route: /buildy's devy and a direct call
        raise SystemExit('mr: steps.dev.mr off: agents raise no MR; the branch is pushed, a person raises it. Nothing was created.')
    missing = [h for h in MR_SECTIONS if h not in body_md]
    if missing:
        print(f'[mr] body is missing {missing} - templates.md "MR spec"', file=sys.stderr)
    for kind in ('mr-title', 'mr-body'):   # the limits first
        if lim := prose_limits(kind):
            print(f'[prose] {lim}', file=sys.stderr)
    prose_gate('mr-title', title)
    with contextlib.suppress(ImportError):   # bullets over a cap joined, nothing cut
        from kitbag import prose_fit; body_md = prose_fit('mr-body', body_md, KIT_DIR)
    prose_gate('mr-body', body_md)
    if _verified_gaps(body_md):
        print('[mr] "## How tested" has neither a "Not run: <gate and why>" nor a "Pure logic: <spec file or node output>" line'
             ' - say what was not run (or "Not run: nothing") - see templates.md "MR spec"', file=sys.stderr)
    if '## How tested' in body_md and not _how_tested_table(body_md):
        print('[mr] "## How tested" is not a table: use "| Check | Result |" rows (templates.md "MR spec")', file=sys.stderr)
    link = task_link()
    if link and link not in body_md:
        print(f'[mr] body has no tracker ({TRACKER_TYPE}) task link', file=sys.stderr)
    if check:
        return 'CHECK OK: title and body pass the limits; push, then mr without --check (nothing was opened)'
    if FOOTER and FOOTER not in body_md:
        body_md = body_md.rstrip() + '\n\n' + FOOTER + '\n'
    host, proj = remote(worktree)
    src = _run(['git', '-C', worktree, 'rev-parse', '--abbrev-ref', 'HEAD'])
    prior_gate(task_of_branch(src), proj, f'devtools.py mr {src}')
    how = gate_how('mrBody')
    if task_of_branch(src) and how == 'builtin:testingDocs' and need_docs():   # doc lines merge needs, from published records; a missing doc fails here, not at merge
        body_md, nodoc = with_doc_lines(body_md, task_of_branch(src))
        for k in nodoc:
            print(f'[mr] WARNING: task {task_of_branch(src)} has no published {k} doc: devtools.py merge refuses this MR until it has one;'
                  f' after the local loop PASS: devtools.py finish (it adds the line to this MR)', file=sys.stderr)
    elif how and not how.startswith('builtin:'):   # a hook checks the body: a refusal is a warning (merge gates it)
        ok, why, _ = process_gate('mrBody', {'task': task_of_branch(src), 'branch': src, 'title': title, 'body': body_md})
        if not ok:
            print(f'[mr] WARNING: steps.policy.gates.mrBody: {why}', file=sys.stderr)
    tgt = tgt or target_of(worktree)
    if not tgt:
        raise SystemExit('no target: no wt record, repos[].target or origin/HEAD: pass it as the 4th argument')
    for r in CFG.get('repos') or []:   # two main lines of one repo: refused
        if isinstance(r, dict) and r.get('targets') and r.get('name', '').lower() == remote(worktree)[1].rsplit('/', 1)[-1].lower():
            resolve_target(r, changed_files(worktree, tgt))
    globs = scope_of(worktree, SCOPE)
    if globs and (no := scope_refusal(changed_files(worktree, tgt), globs, src)):
        raise SystemExit(no)
    ui = _ui_line_missing(worktree, tgt, body_md)
    if ui:
        print(f'[mr] the diff touches templates/styles ({", ".join(ui[:3])}{" ..." if len(ui) > 3 else ""}) but "## How tested" has no'
         ' "UI: <committed spec or screenshot link>" line (or "UI: not a UI change") - templates.md "MR spec"', file=sys.stderr)
    ex = _host('mr.list', type=host, repo=proj, state='opened', source_branch=src)   # one MR per branch: a re-run edits it
    old = next((x for x in ex if isinstance(x, dict) and x.get('web_url')), None) if isinstance(ex, list) else None
    if old:
        up = _host('mr.update', type=host, repo=proj, n=old.get('iid') or old.get('number'), title=title, body=body_md)
        if not (isinstance(up, dict) and up.get('web_url')):
            print(f'[mr] {old["web_url"]} is open from {src}; its body was not updated (git host has no mr.update: {str(up)[:200]}) - edit it by hand', file=sys.stderr)
        mr_labels(host, proj, old, src, title, body_md)
        scope_note(old['web_url'], globs, src)
        return old['web_url']
    m = _host('mr.create', type=host, repo=proj, source=src, target=tgt, title=title, body=body_md)
    url = m.get('web_url') if isinstance(m, dict) else None
    if not url:   # a retry after a timeout: the first call's MR
        ex = _host('mr.list', type=host, repo=proj, state='opened', source_branch=src)
        url = next((x['web_url'] for x in ex if isinstance(x, dict) and x.get('web_url')), None) if isinstance(ex, list) else None
        if url:
            print(f'[mr] an open MR from {src} already exists (a previous call opened it): {url} - update its description if needed', file=sys.stderr)
    if not url:
        why = str(m.get('raw') if isinstance(m, dict) and 'raw' in m else m).strip()   # the host's error (stderr), not null
        raise SystemExit(f'MR not created: {why[-500:] or "no host output"}\nnext: push {src} (crafty.py wt push -Dir <the worktree>; a kit worktree: the land train pushes), check the git host login (skills/crafty/SKILL.md "CLIs") and that {src} has commits over {tgt}; then run mr again (it reuses an open MR)')
    mr_labels(host, proj, m if isinstance(m, dict) and (m.get('iid') or m.get('number')) else {'iid': (re.search(r'(\d+)/?$', url) or [0, ''])[1]}, src, title, body_md)
    scope_note(url, globs, src)
    return url


def mr_labels(host, proj, m, src, title, body_md):
    """MR / PR labels = its task's tags + its repo (owner 2026-11-24): git-host verb mr.labels ({labels} back), else a 'Tags:' body line."""
    tid, n = task_of_branch(src), str(m.get('iid') or m.get('number') or '')
    if not (tid and n and naming_on()):
        return
    k, have = task_key(tid), (state_read(task_file(tid)) or {}).get('tags') or []
    try:
        tg = naming().tags({**({'key': k} if k else {}), 'repo': proj.rsplit('/', 1)[-1]}, have)['tags']
    except ValueError as e:
        return print(f'[mr] labels skipped: {e}', file=sys.stderr)
    if isinstance(r := _host('mr.labels', type=host, repo=proj, n=n, labels=tg), dict) and 'labels' in r:
        return
    line, b = 'Tags: ' + ', '.join(tg), re.sub(r'(?m)^Tags: .*\n?', '', body_md).rstrip()
    if line not in body_md:
        _host('mr.update', type=host, repo=proj, n=n, title=title, body=b.replace(FOOTER, f'{line}\n\n{FOOTER}') if FOOTER and FOOTER in b else f'{b}\n\n{line}\n')


def findings_list(doc):
    """Findings file -> dicts (a list or a report's "findings"); a string = its problem."""
    if isinstance(doc, dict):
        doc = doc.get('findings') if isinstance(doc.get('findings'), list) else [doc]
    return [f if isinstance(f, dict) else {'problem': f} for f in (doc if isinstance(doc, list) else []) if isinstance(f, dict) or (isinstance(f, str) and f.strip())]


def of_mr(items, url, urls):
    """The findings for one MR: those naming it (/5 is not /55; as buildy.js followUps), and those naming none of urls."""
    hit = lambda f, u: re.search(re.escape(u) + r'(?!\d)', str(f.get('mr') or ''))
    return [f for f in items if hit(f, url) or not any(hit(f, u) for u in urls)]


def followups(findings, url):
    """Non-blocking review findings -> a bullet each under the MR body's "## Follow-ups" (above the footer), a repeat once -> the
    bullets added"""
    host, proj, iid, mr = _mr_read(url, 'followups')
    body, key = str(mr.get('description') or mr.get('body') or '').replace('\r\n', '\n'), lambda s: re.sub(r'\W+', ' ', s.split(': ', 1)[-1]).strip().lower()
    sec = re.search(r'(?ms)^## Follow-ups[ \t]*\n(.*?)(?=^## |' + (f'^{re.escape(FOOTER)}|' if FOOTER else '') + r'\Z)', body)
    seen, new = {key(b) for b in re.findall(r'(?m)^- (.+)$', sec.group(1) if sec else '')}, []
    for f in findings:   # revy keys too (retro tidy-14)
        loc = f"{f['file']}{':' + str(f['line']) if f.get('line') else ''}" if f.get('file') else str(f.get('where') or '-')
        txt = ' -> '.join(x for x in (' '.join(str(f.get('problem') or f.get('evidence') or '').split()), ' '.join(str(f.get('change') or '').split())) if x)
        b = f"{f.get('severity') or 'should-fix'}: `{loc}`: {txt[:300]}"
        if txt and key(b) not in seen:
            seen.add(key(b)); new.append(b)
    if not new:
        return []
    add = ''.join(f'- {b}\n' for b in new)
    if sec:
        body = body[:sec.end(1)].rstrip('\n') + '\n' + add + '\n' + body[sec.end(1):].lstrip('\n')
    else:
        cut = body.rfind(FOOTER) if FOOTER and FOOTER in body else len(body)
        body = body[:cut].rstrip() + '\n\n## Follow-ups\n' + add + ('\n' + body[cut:] if cut < len(body) else '')
    up = _host('mr.update', type=host, repo=proj, n=iid, title=mr['title'], body=body)
    if not (isinstance(up, dict) and up.get('web_url')):
        raise SystemExit(f'followups: {url} not updated ({str(up)[:200]}): add these by hand under "## Follow-ups":\n{add}')
    return new


def _mr_read(url, verb):
    """An MR / PR URL, <repo>!<iid> or <group>/<repo>!<iid> -> (host, project, iid, the MR via mr.get); unreadable -> exit."""
    m, r = re.match(rf'^\w+://([^/]+)/(.+?)/{khost.MR_SEG_RX}/(\d+)', str(url)), _norm_ref(url)
    if m and not re.search(r'(^|/)(-|api/v\d+/projects)(/|$)', m.group(2)):   # a URL without its group (host/<repo>/-/merge_requests/<n>: a 404) takes the configured path as <repo>!<n> does
        host, proj, iid = host_kind(m.group(1)), m.group(2).replace('/_git/', '/'), m.group(3)
        proj = _ref_path(host, proj)
    elif r:   # <repo>!<iid> or <group>/<repo>!<iid>: the configured host
        host = host_kind(GITLAB_HOST); proj, iid = _ref_path(host, r[0]), r[1]
    else:
        raise SystemExit(f'{verb}: {url!r} is no MR / PR URL, <repo>!<iid> or <group>/<repo>!<iid>')
    mr = _host('mr.get', type=host, repo=proj, n=iid)
    if not isinstance(mr, dict) or not mr.get('title'):
        raise SystemExit(f'{verb}: {url} not readable: {str(mr)[:200]}')
    return host, proj, iid, mr


def mr_note(url, text):
    """One line on an MR / PR (a doc link, never code): git-host mr.note (a comment), else a body line above the footer (parity fallback)."""
    host, proj, iid, mr = _mr_read(url, 'note')
    r = _host('mr.note', type=host, repo=proj, n=iid, body=text)
    if isinstance(r, dict) and r.get('note'):
        return f'note {url}: comment {r["note"]}'
    b = str(mr.get('description') or mr.get('body') or '').replace('\r\n', '\n').rstrip()
    if text in b:
        return f'note {url}: already in the body'
    up = _host('mr.update', type=host, repo=proj, n=iid, title=mr['title'], body=b.replace(FOOTER, f'{text}\n\n{FOOTER}') if FOOTER and FOOTER in b else f'{b}\n\n{text}\n')
    if not (isinstance(up, dict) and up.get('web_url')):
        raise SystemExit(f'note: {url} not updated ({str(up)[:200]}): add this line by hand: {text}')
    return f'note {url}: body line (no mr.note on {host})'


# ---- merge: merge now or arm merge-when-green; producers first
def _remember_automerge(ref):
    """GitLab drops merge-when-green on a new push (e.g. a rebase): record the intent in .state/automerge.json (under the
    tracking lock, _kit.jsonio.update_tracking); bossy.py track run re-arms it every supervise round until the MR merges."""
    path = kit_path('automerge')
    try:
        with locked(os.path.join(kit_path('tasks', create=True), '_tracking')):
            am = (state_read(path) or {}).get('refs') or {}
            am[ref] = kit_stamp()
            state_write(path, {'refs': am})
    except Exception as e:   # a lost intent is never re-armed
        print(f'[merge] could not record the merge-when-green intent for {ref} in {path}: {e}', file=sys.stderr)


MERGE_WORDS = ('MERGED', 'SCHEDULED', 'WAIT', 'CONFLICT', 'PIPELINE_FAILED', 'NOT_MERGED')
RESOLVE = 'crafty.py wt sync, resolve, re-check, push --force-with-lease to YOUR branch, then run merge again'
def no_doc_rx():
    """'<first required doc's mrLabel>: none' on one line ('none yet, link below' passes); None when no doc is required."""
    d = next((x for x in docs() if x['required']), None)
    return re.compile(r'(?im)^[ \t>*_-]*' + re.escape(d['mrLabel']) + r'[ \t*_]*:[ \t*_]*(none|n/?a)[ \t.]*($|[|;,(\u00b7])') if d else None


def merge_word(res):
    """auto_merge's last-line status word (NOT_MERGED when none)."""
    last = (str(res or '').strip().splitlines() or [''])[-1].strip()
    return last if last in MERGE_WORDS else 'NOT_MERGED'


def _progress(msg):
    print(f'[merge] {msg}', flush=True)


# no stuck_or_timeout_failure: hanging tests cause it too; a retry would hide them
INFRA = ('ci_quota_exceeded', 'runner_system_failure', 'scheduler_failure', 'api_failure',
         'runner_unsupported', 'no_matching_runner')


def _failed(H, hp, iid):
    """PIPELINE_FAILED text; only infra failure_reasons on the failed jobs -> retry the same sha, not a code fix."""
    hp = hp if isinstance(hp, dict) else {}
    jobs = H('ci.jobs', id=str(hp['id'])) if hp.get('id') else []
    bad = [j for j in jobs if isinstance(j, dict) and j.get('status') == 'failed'] if isinstance(jobs, list) else []
    why = sorted({str(j.get('failure_reason') or j.get('reason') or '') for j in bad})   # reason: the ci adapter's normalised word
    if bad and all(j.get('reason') == 'infra' or str(j.get('failure_reason') or '') in INFRA for j in bad):
        return f'INFRA {", ".join(why)}: retry on the same sha; no code change\nPIPELINE_FAILED'
    return f'pipeline {hp.get("status")} on !{iid}: fix it, do not merge\nPIPELINE_FAILED'


def _final(H, iid, put, st, proj):
    """Re-read the MR after the merge call -> result text + status word."""
    m, t0 = {}, time.monotonic()
    for i in range(4):
        m = H('mr.get')
        m = m if isinstance(m, dict) else {}
        if m.get('state') == 'merged' or m.get('merge_when_pipeline_succeeds') or i == 3:
            if i and m.get('state') == 'merged':   # how long the host took to settle after the merge call
                param_obs('merge.rereadSec', time.monotonic() - t0, unit='s')
            break
        _progress(f're-reading !{iid} ({m.get("detailed_merge_status") or m.get("state")})')
        time.sleep(kit_param('merge.rereadSec'))
    put = put if isinstance(put, dict) else {}
    hp = (m.get('head_pipeline') or {}).get('status')
    if m.get('state') == 'merged':
        return f'merged !{iid}\nMERGED'
    if m.get('merge_when_pipeline_succeeds') or put.get('merge_when_pipeline_succeeds') or put.get('auto_merge') == 'kit':   # kit: emulated (bossy.py track run)
        _remember_automerge(f'{proj}!{iid}')
        return f'scheduled: !{iid} merges automatically when the pipeline ({st}) succeeds\nSCHEDULED'
    if m.get('has_conflicts') or m.get('detailed_merge_status') == 'conflict':
        return f'conflict on !{iid}: {RESOLVE}\nCONFLICT'
    if hp in ('failed', 'canceled'):
        return _failed(H, m.get('head_pipeline'), iid)
    if hp in ('running', 'pending') or (not hp and st in ('running', 'pending')):   # the host merges only with required checks
        return f'!{iid}: checks still running, no merge scheduled (no required checks?): run merge again in a few minutes\nWAIT'
    return f'not merged: !{iid} is {m.get("state")} ({m.get("detailed_merge_status")}); merge reply: {str(put)[:300]}\nNOT_MERGED'


def _norm_ref(ref):
    """'web!12', quoted ref, MR/PR URL or alias -> (repo, iid) as bossy.py track stores them."""
    r = str(ref or '').strip().strip('\'"')
    group = host_group()
    m = re.search(rf'://[^/]+/(?P<p>[\w./-]+?)/{khost.MR_SEG_RX}/(?P<i>\d+)', r)
    if m and not re.search(r'(^|/)(-|api/v\d+/projects)(/|$)', m.group('p')):   # .../-/project/<id>/...: no repo path
        p = m.group('p').replace('/_git/', '/')
        if group and p.lower().startswith(group.lower() + '/'):
            p = p[len(group) + 1:]
        r = f"{p}!{m.group('i')}"
    m = re.match(r'^(?P<repo>[\w./-]+)!(?P<iid>\d+)$', r)
    if not m:
        return None
    repo = m.group('repo')
    known = {n for r in CFG.get('repos') or [] if isinstance(r, dict) for n in [r.get('name')] + list(r.get('aliases') or []) if n}
    if '/' in repo and repo.rsplit('/', 1)[-1] in known:   # <group>/<repo>!<iid> -> the configured repo
        repo = repo.rsplit('/', 1)[-1]
    repo = str((CFG.get('repoAliases') or {}).get(repo) or repo)
    return repo, m.group('iid')


def _same_repo(repo, proj):
    """Does a ref's repo ('web', 'group/web') name the origin path ('group/sub/web')?"""
    a, b = repo.lower().strip('/'), proj.lower().strip('/')
    return a == b or b.endswith('/' + a)


def _host_mr_state(host, proj, repo, iid):
    """State of <repo>!<iid> ('' = unknown), path resolved like bossy.py track."""
    if '/' in repo:
        path = repo
    else:
        group = host_group() if host == 'gitlab' else ''
        path = f"{group or proj.rsplit('/', 1)[0]}/{repo}"
    m = _host('mr.get', type=host, repo=path, n=str(iid))
    return str(m.get('state') or '') if isinstance(m, dict) else ''



def unmerged_producers(proj, iid, state_of, tracking=None):
    """Unmerged producers of this MR (<proj>!<iid>) from the tracking file's mergeAfter pairs (track add -MergeAfter);
    state_of(repo, iid) -> 'merged'/'opened'/'closed'/''. -> [(producer ref, state, task id)]."""
    try:
        data = read_tracking(tracking)
    except FileNotFoundError:
        data = {}
    except Exception as e:   # order unknown -> WAIT, never "no producers"
        return [(f'(tracking file unreadable: {e})', 'unknown', '-')]
    out = []
    for tid, t in ((data or {}).get('tasks') or {}).items():
        if not isinstance(t, dict):
            continue
        for pair in t.get('mergeAfter') or []:
            dep, sep, on = str(pair).partition('>')
            d, o = _norm_ref(dep), _norm_ref(on)
            if not sep or not d or not o or str(d[1]) != str(iid):
                continue
            if not _same_repo(d[0], proj):
                print(f'[merge] mergeAfter {pair} (task {tid}) names repo {d[0]}, this remote is {proj}: not applied'
                       ' - add kit.local.json repoAliases if they are the same repo', file=sys.stderr)
                continue
            st = state_of(o[0], o[1])
            if st != 'merged':
                out.append((f'{o[0]}!{o[1]}', st or 'unknown', tid))
    return out


def held(proj):
    """mr-only, or holdMerge: true, a repo, a list (the one check: process_gates.merge_held over this run's CFG)."""
    from crafty.lib.process_gates import merge_held
    return merge_held(proj, CFG)


def no_mr_pipelines(proj):
    """repos[].ci.mrPipelines false: the repo runs CI only on other branches (deploy), so an MR never gets a pipeline."""
    return any(isinstance(r, dict) and isinstance(r.get('ci'), dict) and r['ci'].get('mrPipelines') is False
               and any(_same_repo(str(n), proj) for n in [r.get('name') or ''] + list(r.get('aliases') or []) if n)
               for r in CFG.get('repos') or [])


def auto_merge(worktree, iid, max_wait=90, head=''):
    """Enable auto-merge on MR/PR iid inside worktree within max_wait seconds; head (merge --head) is checked by the proof adapter."""
    STOP_AT[0] = time.time() + max_wait   # 10 s floor per call
    try:
        return _auto_merge(worktree, iid, max_wait)
    finally:
        STOP_AT[0] = 0.0


def _mr_task(m, proj, iid):
    """The task of an MR: its branch's tag, else the tracked task that lists it ('' when none)."""
    return task_of_branch(m.get('source_branch')) or next((t for t, x in (read_tracking().get('tasks') or {}).items() if any(
        (lambda r: r and r[1] == iid and _same_repo(r[0], proj))(_norm_ref(y)) for y in (x or {}).get('mrs') or [])), '')


def bug_prefix():
    """The bug kind's task-name prefix: tracker.kindPrefixes.bug, else [Bug]."""
    return ((CFG.get('tracker') or {}).get('kindPrefixes') or {}).get('bug') or '[Bug]'


def bug_fix_rx():
    """process.bugFixRx, else a bug-fix branch (naming's fix type: naming.branchTypes.fix (fix)/, or bugfix/), a fix(...): title or the bug kind prefix."""
    br = re.escape(str((cfg('naming.branchTypes') or {}).get('fix') or 'fix') + '/') + '|bugfix/'
    return re.compile(py_rx(cfg('process.bugFixRx') or (r'(?im)^(?:' + br + r')|^fix(?:\([^)]*\))?!?:|' + re.escape(bug_prefix()))))


REPRO = re.compile(r'(?i)\brepro(?:duc\w*|s)?\b')


def _repro_row(p):
    """builtin:reproRow for bugFix: the AI testing doc of a bug fix's task has a repro row (no task / no stored rounds: unknown, passes)."""
    tid = p.get('task')   # steps.docs.testing-ai off: no AI doc, so no repro row is due
    rounds = [str(r.get('body') or '') for r in (_pub_read(f'{tid}:testing-ai').get('rounds') or [])] if tid and 'testing-ai' not in off_under('steps.docs.', cfg=CFG) else []
    if not rounds or any(REPRO.search(b) for b in rounds):
        return True, ''
    return (True, '') if _loop_waived(tid) else (False, f'bug fix of task {tid} with no local reproduction in its AI testing doc')


WAIVES_LOCAL = re.compile(r'(?i)\bwaiv\w*\b.*\blocal\b|\blocal\b.*\bwaiv|review-only')   # buildy.js noneWordOk's waives()


def _loop_waived(tid):
    """A proof word on the task (a standing-rule record too) whose question or answer waives the local loop: no repro row is due (tidy-23)."""
    w = _run([*PY, os.path.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py'), 'decide', 'check', '-Gate', 'proof', '-Item', tid, '-MaxHours', str(int(kit_param('decide.scopeWordHours')))], write=False)
    m = re.match(r'^WORD \S+ \([^)]*\): "(.*)" by .*?\| question: (.*)$', w, re.S)
    refused = m and re.match(r'(?i)^\W*(?:B(?=\W|$)|(?:no|nope|nah|never|keep|run|hold|stop|not)\b)', m[1]) and \
        not re.match(r'(?i)^\W*no (problems?|worries|objections?|need to (test|run|wait))\b', m[1])   # buildy.js noneWordOk's refused
    return bool(m) and not refused and bool(WAIVES_LOCAL.search(m[1]) or WAIVES_LOCAL.search(m[2]))


def _repro_gap(m, proj, iid):
    """NOT_MERGED text when steps.policy.gates.bugFix refuses a bug fix (builtin:reproRow: its AI testing doc holds no local reproduction;
    a devy merged a [Bug] fix on unit tests only); '' when no bug fix, the gate passes or --override."""
    if not gate_how('bugFix') or not bug_fix_rx().search(f"{m.get('source_branch') or ''}\n{m.get('title') or ''}"):
        return ''
    tid = _mr_task(m, proj, iid)
    ok, why, how = process_gate('bugFix', {'task': tid, 'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '', 'title': m.get('title') or ''})
    if ok:
        return ''
    if OVERRIDE:
        kitlog('calls', 'repro-override', {'task': tid, 'mr': f'{proj}!{iid}', 'reason': OVERRIDE})
        return ''
    if how != 'builtin:reproRow':
        return f'!{iid}: steps.policy.gates.bugFix ({how}): {why}; --override "<why>" passes, logged\nNOT_MERGED'
    nd = ' (--no-docs exempts the testing docs, not this bug-fix proof)' if NO_DOCS else ''   # !709: --no-docs alone read as enough
    return (f'!{iid}: the miss is the "repro" row of {tid}:testing-ai only{nd}: {why}. Reproduce it first (envy SKILL.md "Debug locally"),'
            f' add the row (the bug before the fix, the same steps after; not reproducible locally: the row says why),'
            f' devtools.py doc --key {tid}:testing-ai, merge again; or --override "<the repro evidence>" passes, logged\nNOT_MERGED')


def _merge_docs(m, proj, iid, H, body):
    """builtin:testingDocs for merge -> NOT_MERGED text or '': a task MR (a tracker task link in its body) links every required doc
    (written here from the published records), its first doc line never says "none", its AI doc has no ai_doc_gaps (a
    waiver line passes); --no-docs passes, logged, and still
    writes a task's published doc lines (a waiver changes when docs come, never drops them: owner 2026-12-10)."""
    req, link = [d for d in docs() if d['required']], task_link()
    if NO_DOCS:   # 2026-11-21: a refused foundation MR stalled 5 areas
        kitlog('calls', 'docs-exempt', {'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '', 'reason': NO_DOCS})
        _progress(f'!{iid}: testing-docs gate passed by --no-docs ({NO_DOCS}), logged')
        tid = _mr_task(m, proj, iid) if req and link and link in body and not all(doc_link_rx(d).search(body) for d in req) else ''
        if tid and (new := with_doc_lines(body, tid)[0]) != body and isinstance(H('mr.update', title=m.get('title') or '', body=new), dict):
            _progress(f'!{iid}: testing doc lines written from task {tid}\'s published docs')
        return ''
    tid = _mr_task(m, proj, iid) if link and link in body else ''
    if link and link in body and not all(doc_link_rx(d).search(body) for d in req):   # a task's MR: the docs linked first
        new, nodoc = with_doc_lines(body, tid) if tid else (body, [d['key'] for d in req])
        if nodoc or not isinstance(H('mr.update', title=m.get('title') or '', body=new), dict):   # body fixed here: 4 runs lost merges to it
            return (f'!{iid}: a task MR without {" and ".join(chr(34) + d["mrLabel"] + ": <url>" + chr(34) for d in req)} lines (task {tid or "unknown"}: no published {" / ".join(nodoc) or "doc write"});'
                    f' after the local loop PASS: devtools.py finish (it writes them), merge again\nNOT_MERGED')
        _progress(f'!{iid}: testing doc lines written from task {tid}\'s published docs'); body = new
    nd = no_doc_rx()
    if nd and nd.search(body):   # merged 3x with no doc
        return (f'!{iid}: the MR body says "{req[0]["mrLabel"]}: none"; every change gets a human testing doc: write it, devtools.py doc, '
                f'put its link in the MR body, merge again\nNOT_MERGED')
    return merge_quality_gap(tid, iid) if tid else ''   # the finish gate on every route (owner 2026-12-10)


BUILTIN_GATES.update({'testingDocs': {'finish': _finish_strict}, 'reproRow': {'bugFix': _repro_row}})   # merge / mrBody testingDocs: inline (host calls)


def _auto_merge(worktree, iid, max_wait):
    """Merge when green (host auto-merge), at once when green or without CI; waits <= max_wait s. Last line: a merge_word
    (MERGED SCHEDULED WAIT CONFLICT PIPELINE_FAILED NOT_MERGED); an unmerged producer (track -MergeAfter): WAIT."""
    iid = str(iid).strip().rsplit('!', 1)[-1].lstrip('#')   # '!203' / 'web!203' / '#12' -> the number
    host, proj = remote(worktree)
    if held(proj):
        return f'{proj}!{iid} held (holdMerge / mr-only): a person merges it\nNOT_MERGED'
    waiting = unmerged_producers(proj, iid, lambda r, i: _host_mr_state(host, proj, r, i))
    if waiting:
        lines =[f'waiting for producer {ref} ({st}; task {tid}): {proj}!{iid} merges only after it' for ref, st, tid in waiting]
        if any(st == 'closed' for _, st, _ in waiting):
            return '\n'.join(lines) + '\nproducer MR closed: fix the merge order (bossy.py track add -Task <t> -MergeAfter <producer>) with the coordinator\nNOT_MERGED'
        return '\n'.join(lines) + '\nnot merged now: bossy.py track run (supervise) merges it once the producer merged\nWAIT'
    H = _mr_api(host, proj, iid)
    for i in range(2):   # one retry: a blip must not cost an agent round
        raw = H('mr.get')
        m = raw if isinstance(raw, dict) else {}
        if m.get('state') or i:
            break
        time.sleep(kit_param('merge.rereadSec'))
    if m.get('state') == 'merged':
        return f'already merged !{iid}\nMERGED'
    if not m.get('state'):
        return f'!{iid}: no MR state from the git host for {proj} (auth status? network? path?); reply: {str(raw)[:300]}\nWAIT'
    if m.get('state') != 'opened':
        return f'!{iid} is {m.get("state")}, not open\nNOT_MERGED'
    ref = f'{proj.rsplit("/", 1)[-1]}!{iid}'
    if globs := merge_scope(SCOPE, scope_of(worktree, '', ref, branch=m.get('source_branch') or '')):   # the host's diff: what merges
        ch = H('mr.changes')
        ch = ch if isinstance(ch, dict) else {}
        files = sorted({p for c in ch.get('changes') or [] for p in (c.get('new_path'), c.get('old_path')) if p})
        if ch.get('overflow') or not files or (len(files) >= 100 and host != 'gitlab'):   # unpaged lists stop at 100: a cut list is no in-area proof
            files.append('<the host change list is empty or cut: merge by hand or --scope-ok>')
        scope_note(m.get('web_url') or '', globs, m.get('source_branch') or '')
        if no := scope_refusal(files, globs, m.get('source_branch') or '', ref, 'merge'):
            return f'!{iid}: {no}\nNOT_MERGED'
    body = str(m.get('description') or m.get('body') or '').replace('\r\n', '\n')
    if gate_how('merge') == 'builtin:testingDocs':   # the lines are always written; steps.dev.gate.merge decides whether a gap refuses
        if need_docs() and (no := _merge_docs(m, proj, iid, H, body)) and gate_fail('merge', no.replace('\nNOT_MERGED', '')):
            return no
    elif gate_how('merge'):   # a hook: the MR facts on stdin
        ok, why, how = process_gate('merge', {'task': _mr_task(m, proj, iid), 'mr': f'{proj}!{iid}', 'branch': m.get('source_branch') or '',
                                              'target': m.get('target_branch') or '', 'title': m.get('title') or '', 'body': body})
        if not ok:
            return f'!{iid}: steps.policy.gates.merge ({how}): {why}\nNOT_MERGED'
    if gap := _repro_gap(m, proj, iid):
        return gap
    if gap := globals().get('merge_loop_gap', lambda *a: '')(m, proj, iid, worktree): return gap
    if m.get('has_conflicts') or m.get('detailed_merge_status') == 'conflict':
        return f'CONFLICT: {RESOLVE}\nCONFLICT'
    st = (m.get('head_pipeline') or {}).get('status')
    if st in ('failed', 'canceled'):
        return _failed(H, m.get('head_pipeline'), iid)
    # no CI config: merge now; no pipeline 5 min after an update: NOT_MERGED
    no_ci = False
    if st is None:
        if no_mr_pipelines(proj):
            no_ci = True
            _progress(f'repos[].ci.mrPipelines is false for {proj} (CI runs on other branches only): merging !{iid} on review + local checks')
        elif H('ci.config', ref=m.get('target_branch') or '') is False:
            no_ci = True
            _progress(f'repo has no CI (no CI config on {m.get("target_branch")}): merging !{iid} now')
        else:
            from datetime import datetime, timezone
            sha = m.get('sha') or ''

            def _no_ci():   # HEAD pipelines only
                runs = H('ci.runs', repo=str(m.get('source_project_id') or proj), ref=m.get('source_branch') or '', sha=sha, per_page=5)
                if not isinstance(runs, list):   # unknown, never 'no CI'
                    return False, False
                head = [p for p in runs if isinstance(p, dict) and (not sha or p.get('sha') == sha)]
                return not head, bool(head)

            when = m.get('updated_at') or m.get('created_at') or ''
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(when.replace('Z', '+00:00'))).total_seconds() if when else 0
            none_yet, has = _no_ci()
            waited, poll, no_ci_after = 0, kit_param('merge.ciPollSec'), kit_param('merge.noCiAfterSec')
            while none_yet and age + waited <= no_ci_after and waited + poll <= max_wait:   # progress: a tool timeout kills a silent sleep
                _progress(f'no pipeline on !{iid} yet; checking again in {poll:g} s ({int(no_ci_after - age - waited)} s until it counts as no CI)')
                time.sleep(poll)
                waited += poll
                none_yet, has = _no_ci()
            if has:
                st = 'running'
            if none_yet and age + waited > no_ci_after:   # never merge without CI
                return (f'no pipeline for the head of !{iid} although the repo has CI (skipped by rules or never started): '
                  f'run it, then merge again (or the coordinator merges by hand)\nNOT_MERGED')
            if not has:
                return f'WAIT: no pipeline on !{iid} yet (a pipeline is still expected); run merge again in {int(max(30, no_ci_after + 10 - age - waited)) if none_yet else 60} s\nWAIT'
    if st in ('manual', 'skipped'):   # merge-when-green never fires
        return f'pipeline {st} on !{iid}: start its manual jobs (or ask the coordinator), then run merge again\nNOT_MERGED'
    if st == 'scheduled':
        return f'pipeline scheduled (delayed job) on !{iid}: run merge again once it runs\nWAIT'
    put = H('mr.merge', sha=m.get('sha') or '', auto=st != 'success' and not no_ci)   # sha: a later push refuses it
    return _final(H, iid, put, st, proj)



# ---- docs: make_doc / make_evidence -> ADAPTERS['report'][reports.type]
_q = lambda s: subprocess.list2cmdline([str(s)]) if os.name == 'nt' else __import__('shlex').quote(str(s))


def keep_doc(title, path, keep=None, url=None):
    """Copy into keep (default <runtime>/work/docs); already there: in place; url = the kept file of an earlier publish."""
    if keep and os.path.abspath(keep) == os.path.dirname(os.path.abspath(path)):
        return path
    slug = re.sub(r'[^A-Za-z0-9]+', '-', title).strip('-')[:80] or 'doc'
    dst = url if url and not re.match(r'https?://', url) and os.path.splitext(url)[1] == os.path.splitext(path)[1] else \
        os.path.join(keep or kit_path('docs', create=True), slug + os.path.splitext(path)[1])
    if os.path.abspath(dst) != os.path.abspath(path):
        shutil.copyfile(path, dst)
    return dst


def kept_evidence(a):
    """Evidence of a kept doc (markdown, html, pdf): copied to <keep or docs>/<name>/, the folder reused by key; links = file URIs
    (the kept doc, its HTML and the printed PDF open them)."""
    from pathlib import Path
    d = a['folder'] if a.get('folder') and os.path.isdir(a['folder']) else os.path.join(
        a['parent'] if a.get('parent') and os.path.isdir(a['parent']) else kit_path('docs', create=True),
        re.sub(r'[^A-Za-z0-9]+', '-', a['name']).strip('-')[:80] or 'evidence')
    d = os.path.abspath(d)   # a file URI needs an absolute path
    os.makedirs(d, exist_ok=True)
    out = {}
    for p in a['files']:   # a file not copied is left out (the caller warns)
        dst = os.path.join(d, os.path.basename(p))
        try:
            if os.path.abspath(dst) != os.path.abspath(p):
                shutil.copyfile(p, dst)
        except OSError as e:
            print(f'evidence: {os.path.basename(p)} not kept: {e}', file=sys.stderr)
            continue
        out[os.path.basename(p)] = {'src': Path(dst).as_uri(), 'link': Path(dst).as_uri()}
    return {'folderId': d, 'folderLink': Path(d).as_uri(), 'label': 'docs folder', 'files': out}


def _cells(row):
    """A Markdown table row's cells; empty ones kept (a fresh human doc's Result / Evidence)."""
    r = row.strip()
    r = r[1:] if r.startswith('|') else r
    return [c.strip() for c in re.split(r'(?<!\\)\|', r[:-1] if r.endswith('|') and not r.endswith('\\|') else r)]   # \| stays inside its cell


# inline styles only: Google Docs' HTML import keeps just span / cell styles and header widths
CODE_CSS = "font-family:'Roboto Mono';font-size:9pt;background-color:#f1f3f4"
CELL_CSS = 'vertical-align:top;padding:4pt'
HEAD_CSS = CELL_CSS + ';background-color:#e8eaed'
COL_ROLES = ((30, r'screenshot|ui steps'), (12, r'extra evidence'), (20, r'expected on screen'),   # the human doc: the screenshot readable
             (5, r'#|no\.?|id|round'), (10, r'type|result|status|date|verdict|retest'), (20, r'evidence|links?|fix commit|bugs found'),
             (25, r'expected|observed|pass rule|saw|why|value'), (40, r'steps?\b.*|check|goal|how checked|what.*|cases run|item|setting'))


def col_widths(headers):
    """Column widths in % by header role (# 5, Step 40, Expected 25, Result 10, Evidence 20; human doc: UI steps 30, Expected on
    screen 20, Screenshot 30, Extra evidence 12; others share the rest); None: no known role."""
    w = [next((p for p, rx in COL_ROLES if re.fullmatch(rx, re.sub(r'[*_`]', '', h).strip().lower())), 0) for h in headers]
    if not any(w):
        return None
    w = [x or max(10, (100 - sum(w)) // max(1, w.count(0))) for x in w]
    return [round(x * 100 / sum(w), 1) for x in w]


PAGE_PT = 468   # Google Doc text width (8.5 in page, 1 in margins)


def cell_img_px(pct):
    """Widest image (px) that fits a cell of pct % of the page: the cell's width less its 4 pt padding each side, less a border px."""
    return max(40, int((pct * PAGE_PT / 100 - 8) * 4 / 3) - 2)


def full_link(src):
    """The full-size view of an image src: a Drive file's /file/d/<id>/view, any other src itself."""
    m = re.search(r'drive\.google\.com/(?:uc|open|thumbnail)\?(?:[^"\s]*&(?:amp;)?)?id=([\w-]+)|drive\.google\.com/file/d/([\w-]+)|googleusercontent\.com/d/([\w-]+)', src)
    return f'https://drive.google.com/file/d/{m[1] or m[2] or m[3]}/view' if m else src


def md_to_html(md, title=''):
    """Dependency-free Markdown -> HTML for `doc` (gws uploads Markdown as plain text): headings, tables (bold shaded header,
    widths by role, an image fits its cell with an "open full" link), lists, emphasis, code, links, images, rules."""

    def img(m, cap):
        w = min(600, int(m[3] or m[4] or 600))   # default and cap 600 px (the page width)
        if not cap:
            return f'<p><img src="{m[2]}" width="{w}"><br><i>{m[1]}</i></p>'
        return f'<p><img src="{m[2]}" width="{min(w, cap)}"><br><i>{m[1]}</i><br><a href="{full_link(m[2])}"{new_tab(full_link(m[2]))}>open full</a></p>'

    new_tab = lambda u: ' target="_blank" rel="noopener"' if re.match(r'https?://', u) else ''   # ui-check: a web link never replaces the doc

    def inline(t, cap=None):
        t = html.escape(t, quote=False).replace('&lt;br&gt;', '<br>')   # a line break inside a table cell (evidence previews)
        code = []   # code spans set aside: emphasis and link rules never touch them
        t = re.sub(r'`([^`]+)`', lambda m: code.append(m[1]) or f'\0{len(code) - 1}\0', t)
        t = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', t)
        t = re.sub(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])', r'<i>\1</i>', t)
        # images before links: ![alt](url "width px"); in a cell: cell-fit, stacked, each linked
        t = re.sub(r'!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;(\d+)&quot;|\s+"(\d+)")?\)', lambda m: img(m, cap), t)
        t = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', lambda m: f'<a href="{m[2]}"{new_tab(m[2])}>{m[1]}</a>', t)
        return re.sub(r'\0(\d+)\0', lambda m: f'<span style="{CODE_CSS}">{code[int(m[1])]}</span>', t)

    out, lines, i, lst = [], md.splitlines(), 0, None
    def close():
        nonlocal lst
        if lst:
            out.append(f'</{lst}>')
            lst = None
    while i < len(lines):
        l = lines[i]
        if l.strip().startswith('```'):
            close(); j = i + 1
            while j < len(lines) and not lines[j].strip().startswith('```'):
                j += 1
            out.append(f'<pre style="{CODE_CSS}">' + html.escape('\n'.join(lines[i + 1:j])) + '</pre>'); i = j + 1; continue
        if l.startswith('|') and i + 1 < len(lines) and re.match(r'^\|[\s:|-]+\|?\s*$', lines[i + 1]):
            close(); head = _cells(l); cw = col_widths(head) or [None] * len(head)
            caps = [cell_img_px(w or 100 / len(head)) for w in cw]   # no known role: the renderer shares the width evenly
            rows = ['<tr>' + ''.join(f'<th style="{HEAD_CSS}{f";width:{w}%" if w else ""}"><b>{inline(c)}</b></th>' for c, w in zip(head, cw)) + '</tr>']
            i += 2
            while i < len(lines) and lines[i].startswith('|'):
                rows.append('<tr>' + ''.join(f'<td data-l="{html.escape(re.sub(r"[*`]", "", head[j]) if j < len(head) else "", quote=True)}" style="{CELL_CSS}">{inline(c.replace(chr(92) + "|", "|"), caps[j] if j < len(caps) else caps[-1])}</td>'
                                             for j, c in enumerate(_cells(lines[i]))) + '</tr>'); i += 1
            out.append(f'<table border="1" style="border-collapse:collapse{";width:100%" if any(cw) else ""}">' + ''.join(rows) + '</table>'); continue
        m = re.match(r'^(#{1,6})\s+(.*)$', l)
        if m:
            close(); n = len(m.group(1)); out.append(f'<h{n}>{inline(m.group(2))}</h{n}>'); i += 1; continue
        m = re.match(r'^\s*([-*+]|\d+[.)])\s+(.*)$', l)
        if m:
            kind = 'ol' if m.group(1)[0].isdigit() else 'ul'
            if lst != kind:
                close(); out.append(f'<{kind}>'); lst = kind
            out.append(f'<li>{inline(m.group(2))}</li>'); i += 1; continue
        close()
        if re.match(r'^\s*([-*_])(\s*\1){2,}\s*$', l):
            out.append('<hr>')
        elif l.strip():
            out.append(f'<p>{inline(l)}</p>')
        i += 1
    close()
    # a phone (390 px): each row stacks, a cell under its column name
    narrow = ('<style>@media (max-width:640px){table,tbody,tr,td{display:block;width:auto!important}td{overflow-wrap:anywhere}tr:first-child{display:none}'
              'td::before{content:attr(data-l);display:block;font-weight:bold}}</style>')
    return f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>{narrow}</head><body>' + '\n'.join(out) + '</body></html>'


def _html_of(a):
    """a's file as HTML (Markdown -> <name>.doc.html)."""
    p = a['path']
    if not p.lower().endswith(('.md', '.markdown')):
        return p
    conv = os.path.splitext(p)[0] + '.doc.html'
    with open(p, encoding='utf-8') as fh, open(conv, 'w', encoding='utf-8') as out:
        out.write(md_to_html(fh.read(), a['title']))
    return conv


def make_doc(title, path, parent=None, url=None, tags=(), old_tags=()):
    """Publish via reports.type -> URL or kept path; parent: a remote id or folder; url: an earlier publish, updated in place
    where the adapter can; tags: its task's (a 'tags' adapter sets them natively)."""
    ad = ADAPTERS['report'].get(REPORT_TYPE) or no_report_adapter()
    keep = parent if parent and os.path.isdir(parent) else None
    return ad['publish']({'title': title, 'path': path, 'parent': None if keep else parent, 'keep': keep, 'url': url, 'tags': list(tags), 'oldTags': list(old_tags)})


def doc_tags(tid):
    """A doc's tags = its task's (task index, else from its kit key): specs, testing docs, QA reports filter like tasks (owner 2026-11-24)."""
    if not (tid and naming_on()):
        return []
    have, k = (state_read(task_file(tid)) or {}).get('tags') or [], task_key(tid)
    try:
        return list(have) or (naming().tags({'key': k}, [])['tags'] if k else [])
    except ValueError:
        return list(have)


def with_tags(text, ext, tags):
    """The 'Tags: a, b' line under the title (Markdown) or first in the body (HTML), an older one replaced: every doc store shows it."""
    line = 'Tags: ' + ', '.join(tags)
    if ext == '.html':
        t = re.sub(r'<p>Tags: [^<]*</p>', '', text)
        return t if not tags else t.replace('<body>', f'<body><p>{html.escape(line)}</p>', 1) if '<body>' in t else f'<p>{html.escape(line)}</p>' + t
    t = re.sub(r'(?m)^Tags: .*\n\n?', '', text)
    m = re.match(r'# .*\n', t)
    return t if not tags else t[:m.end()] + f'\n{line}\n' + t[m.end():] if m else f'{line}\n\n' + t


def redact_files(files):
    """Text evidence masked in place before upload (retro: a saved request body with a test password reached Drive): JSON keys
    matching _paths.log.secretKey -> [redacted], strings through the log's secret masks (emails stay: test data)."""
    import kitbag
    rxs = [(rx, r) for rx, r in kitbag._MASKS if 'redacted' in r]

    def red(v):
        if isinstance(v, dict):
            return {k: '[redacted]' if re.search(kitbag.LOG['secretKey'], str(k)) and v[k] not in (None, '') else red(x) for k, x in v.items()}
        if isinstance(v, list):
            return [red(x) for x in v]
        for rx, r in rxs if isinstance(v, str) else ():
            v = rx.sub(r, v)
        return v
    for f in [f for f in files if re.search(r'\.(json|har|txt|log)$', str(f), re.I) and os.path.isfile(f)]:
        try:
            t = open(f, encoding='utf-8-sig', newline='').read()
        except UnicodeDecodeError:   # not UTF-8 text: never rewritten
            continue
        try:
            j = json.loads(t)
            n = t if red(j) == j else json.dumps(red(j), indent=2, ensure_ascii=False)
        except ValueError:
            n = red(t)
        if n != t:
            open(f, 'w', encoding='utf-8', newline='').write(n)
            print(f'[evidence] {os.path.basename(f)}: secrets redacted before upload', file=sys.stderr)


def make_evidence(name, files, folder=None, parent=None, key=None, dry=False):
    """Host evidence files -> {folderId, folderLink, label, files}; {} = they stay in the run folder; key: reuse its folder.
    Store (kitlib/crafty/parity.json): reports.evidence report (default: the report host) | local | command (reports.evidenceCommand).
    dry: the store resolved and the files checked, nothing redacted or uploaded; links are dry-run:<path>."""
    st = str(RCFG.get('evidence') or 'report').lower()
    ad = ADAPTERS['report'].get(REPORT_TYPE)
    if ad is None and st == 'report':   # evidence stays in the run folder; say why once
        print(f'reports.type {REPORT_TYPE}: no such report adapter, evidence stays in the run folder', file=sys.stderr)
    fn = {'local': None, 'command': _evidence_command}.get(st, (ad or {}).get('evidence'))
    if not fn:
        return {}
    if dry:
        miss = [f for f in files if not os.path.isfile(f)]
        if miss:
            raise SystemExit(f'devtools.py evidence --dry-run: no such file {miss[0]}')
        return {'dryRun': True, 'store': st, 'type': REPORT_TYPE, 'label': name, 'folderId': folder or (_pub_read(key) if key else {}).get('folderId'),
                'files': {os.path.basename(f): {'link': f'dry-run:{f}'} for f in files}}
    redact_files(files)
    rec = _pub_read(key) if key else {}
    out = fn({'name': name, 'files': files, 'folder': folder or rec.get('folderId'), 'parent': parent})
    if key and out.get('folderId'):
        _pub_update(key, folderId=out['folderId'], folderLink=out.get('folderLink') or rec.get('folderLink'))
        out['folderLink'] = out.get('folderLink') or rec.get('folderLink')
    return out


# ---- publish: one artefact per key (<task or run>:<kind>), same link every round; .state/published/
PUB_KINDS = {'testing-doc': 'append', 'testing-ai': 'append', 'qa-report': 'append'}   # other kinds: replace
GOALS_MARK = re.compile(r'(?m)^#{1,2} (Testing goals\b|Goals \(what must be true\))')   # templates.md "Testing goals"
CHECKS_TABLE = re.compile(r'(?im)^\|\s*#\s*\|\s*(UI steps\s*\|\s*Expected on screen\s*\|\s*Screenshot\s*\|\s*Extra evidence\s*\|\s*Result|Steps\s*\|\s*Expected\s*\|\s*Result\s*\|\s*Evidence)\s*\|')   # "Human testing doc" (positive cases; the 5-column form: docs before 2026-11-20)
HUMAN_HEAD = ['#', 'UI steps', 'Expected on screen', 'Screenshot', 'Extra evidence', 'Result']
# a human check names what a person clicks and sees, never an endpoint (owner 2026-11-20)
API_WORDS = re.compile(r'(?i)\bcurl\b|/api/|\bpayload\b|\brequest body\b|\bpostman\b|\bswagger\b|\b(call|calls|send|sends|hit|invoke)\b[^.|]{0,25}\bAPI\b'
                       r'|(?-i:\b(GET|POST|PUT|PATCH|DELETE)(\s+/(?=[\w{:.-])|\s+request\b))')
EV_LABEL = re.compile(r'\s*((?:\*\*[^*]+\*\*\s*)+(?:[A-Z][A-Z _]*(?:\([^)]*\))?:)?\s*)')   # '**V1** PASS: ' / '**stg** ' before a check's evidence
IMG_MD = re.compile(r'!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>')
AI_TABLE = re.compile(r'(?im)^\|\s*#\s*\|\s*Type\s*\|\s*Steps\s*/\s*API call[^|]*\|\s*Expected\s*\|\s*Result\s*\|\s*Evidence\s*\|')   # "Testing doc (AI)"
ROUNDS_TABLE = re.compile(r'(?im)^\|\s*Round\s*\|\s*Date\s*\|\s*Cases run\s*\|\s*Result\s*\|\s*Bugs found\s*\|\s*Fix commit\s*\|\s*Retest\s*\|[^\n]*\n\|[-:| ]+\|[ \t]*\n?((?:\|[^\n]*\n?)*)')   # its loop history


def _pub_file(key):
    return os.path.join(kit_path('published', create=True), re.sub(r'[^\w.-]+', '_', key) + '.json')


def _pub_read(key):
    try:
        with open(_pub_file(key), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _pub_write(key, rec):
    """The key's record (bodies, rounds); a task doc kind also points the task index (.state/tasks/<id>.json docs.<kind>) at it."""
    rec = state_write(_pub_file(key), rec)
    scope, _, kind = key.rpartition(':')
    tasks = kit_path('tasks')
    if scope and (kind in ('testing-doc', 'testing-ai') or os.path.isfile(os.path.join(tasks, re.sub(r'[^\w.-]', '_', scope) + '.json'))):
        try:
            task_index(scope, lambda x: x['docs'].__setitem__(kind, {k: rec.get(k) for k in ('key', 'url', 'type', 'title', 'updated')}), tasks)
        except Exception as e:   # the doc is published; only its pointer is missing
            print(f'[publish] {key}: task index not updated: {e}', file=sys.stderr)


def _pub_update(key, **fields):
    """Merge fields into a key's record under its lock (publish holds the same lock for a whole round)."""
    with locked(_pub_file(key)):
        _pub_write(key, {**_pub_read(key), 'key': key, **fields, 'updated': time.strftime('%Y-%m-%d %H:%M')})


def _at_time(step):
    """`at` as an instant (text order put +05:30 after newer Z); bad = oldest."""
    try:
        return datetime.fromisoformat(str(step.get('at', '')).replace('Z', '+00:00')).astimezone()
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def local_pass(task):
    """Newest `crafty.py checkpoint -Step loop -Item <task>` evidence of any agent: (True|False|None, evidence), the step in .last;
    an item sharing a tracked MR with the task counts (retro 1124)."""
    last, tr = None, read_tracking().get('tasks') or {}
    mrs = set((tr.get(task) or {}).get('mrs') or [])
    ids = {task} | {t for t, o in tr.items() if mrs & set((o or {}).get('mrs') or [])}
    for f in glob.glob(os.path.join(kit_path('agents'), '*', 'resume*.json')):   # resume-<run>.json; old resume.json
        try:
            with open(f, encoding='utf-8') as fh:
                steps = json.load(fh).get('steps') or []
        except (OSError, ValueError):
            continue
        for s in steps:
            if str(s.get('step', '')).lower() == 'loop' and ids & set(re.split(r'[\s,;]+', str(s.get('item', '')))) and (not last or _at_time(s) >= _at_time(last)):
                last = s
    local_pass.last = last
    if not last:
        return None, ''
    ev = str(last.get('evidence', ''))
    return bool(re.search(r'\bPASS\b', ev) and not re.search(r'\b(FAIL|BLOCKED)\b', ev)), ev


def loop_gate(where, ev=''):
    """A missing local loop PASS refuses only under steps.dev.local block; warn prints, off passes (every route:
    finish, doc publish, merge, /buildy; owner 2026-12-15 "no local testing unless i say")."""
    pol = str(step('steps.dev.local', CFG) or 'block')
    if pol == 'warn':
        print(f'[{where}] WARN (steps.dev.local warn): local loop {ev[:60] or "not recorded"}, not PASS', file=sys.stderr)
    return pol == 'block'


def _demote(md):
    """A round's Markdown under a '## Round' heading: its H1 dropped, every other heading one level down."""
    return re.sub(r'(?m)^(#{1,5}) ', r'#\1 ', re.sub(r'\A\s*# [^\n]*\n', '', md))


def _body_of(h):
    m = re.search(r'(?is)<body[^>]*>(.*)</body>', h)
    return m.group(1) if m else h


def _table_rows(md, cells=None, full=False):
    """Rows of each table with '#', 'Result', 'Evidence' (or 'Screenshot' + 'Extra evidence'): [(id, result, evidence)] (full: + other
    cells); cells {id: {result, evidence}} -> the Markdown filled (images -> Screenshot, rest -> Extra evidence). -> (rows, md)"""
    out, rows, cols = [], [], None
    one = lambda v: re.sub(r'\s*\n\s*', ' ', str(v or '')).replace('|', '\\|')   # a newline would end the row
    for line in md.split('\n'):
        c = _cells(line) if line.lstrip().startswith('|') else None
        low = [x.lower() for x in c] if c else []
        if c and '#' in low and 'result' in low and ('evidence' in low or 'screenshot' in low):
            cols = {n: i for i, n in enumerate(low)}
            evc = [cols[n] for n in ('evidence', 'screenshot', 'extra evidence') if n in cols]
        elif c and cols and not re.fullmatch(r'[\s|:-]+', line) and len(c) == len(cols):
            rows.append((c[cols['#']], c[cols['result']], ' '.join(c[j] for j in evc if c[j])) + ((' | '.join(x for j, x in enumerate(c) if j not in [cols['#'], cols['result']] + evc),) if full else ()))
            if cells and c[cols['#']] in cells:
                ev = str(cells[c[cols['#']]].get('evidence') or '')
                c[cols['result']] = one(cells[c[cols['#']]].get('result'))
                if 'evidence' in cols:
                    c[cols['evidence']] = one(ev)
                else:
                    segs = [(m.group(1) if (m := EV_LABEL.match(s)) else '', s) for s in ev.split('<br>')]   # one segment per check / env
                    c[cols['screenshot']] = one('<br>'.join(lb + ' '.join(im) for lb, s in segs if (im := IMG_MD.findall(s))))
                    if 'extra evidence' in cols:
                        c[cols['extra evidence']] = one('<br>'.join(r for lb, s in segs if (r := re.sub(r'\s{2,}', ' ', IMG_MD.sub('', s)).strip()) and r != lb.strip()))
                line = '| ' + ' | '.join(c) + ' |'
        elif not c:
            cols = None
        out.append(line)
    return rows, '\n'.join(out)


def _refs(c):
    """The human-doc rows a run check covers: its `case` (ids), else its screen's leading row id ('T1 Bulk ...')."""
    r = c.get('case') if isinstance(c, dict) else None
    if r:
        return [x for x in (r if isinstance(r, list) else re.split(r'[\s,;]+', str(r))) if x]
    m = re.match(r'\s*([A-Za-z]*\d+[a-z]?)\b', str((c or {}).get('screen') or '')) if isinstance(c, dict) else None
    return [m.group(1)] if m else []


def _row_cells(md, cells):
    """A run's cells {check id: {result, evidence, case, screen, why}} -> cells per human-doc row id (+ ids, why): the row's own check,
    else every check that covers it (_refs) in one cell: FAIL > NOT TESTED > PENDING > PASS (out-of-scope ones count only alone)."""
    out, nat = {}, lambda x: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', x[0])]
    for rid, *_ in _table_rows(md)[0]:
        by = sorted(((cid, c) for cid, c in cells.items() if cid == rid or rid in _refs(c)), key=nat)
        if not by:
            continue
        if len(by) == 1 and by[0][0] == rid:   # the row's own check alone: its cell as is
            out[rid] = dict(cells[rid], ids=[rid])
            continue
        res = [str(c.get('result') or '').upper() for _, c in by]
        live = [x for x in res if not x.startswith('OUT OF SCOPE')] or res
        word = next((w for w in ('FAIL', 'NOT TESTED', 'PENDING') if any(x.startswith(w) for x in live)), None) or (
            'OUT OF SCOPE' if all(x.startswith('OUT OF SCOPE') for x in res) else 'PASS' if all(x.startswith('PASS') for x in live) else 'NOT TESTED')   # an empty / unknown result never reads PASS
        out[rid] = {'result': f'{word} ({", ".join(cid for cid, _ in by)})', 'ids': [cid for cid, _ in by],
                    'why': '; '.join(c['why'] for _, c in by if c.get('why') and _word(c.get('result')) == word),
                    'evidence': '<br>'.join(f'**{cid}** {c.get("result") or ""}: {c.get("evidence") or c.get("why") or "none"}' for cid, c in by)}
    return out


def _word(result):
    """A cell's result word ('PASS (V1, V2)' -> PASS); empty or unknown -> NOT TESTED, never PASS."""
    r = str(result or '').upper()
    return next((w for w in ('PASS', 'FAIL', 'NOT TESTED', 'PENDING', 'OUT OF SCOPE') if r.startswith(w)), 'NOT TESTED')


def _runs_cells(md, runs):
    """Each human-doc row over its runs (oldest first): the newest PASS / FAIL decides (a later NOT TESTED, PENDING or OUT OF
    SCOPE never replaces it); 2+ runs: each by env, others after ' · ' with their why; one run: its cell as is."""
    per, out = {}, {}
    for r in runs:
        for rid, c in _row_cells(md, r.get('cells') or {}).items():
            per.setdefault(rid, []).append((r.get('label') or r.get('id') or 'env', c))
    for rid, got in per.items():
        if len(got) == 1:
            out[rid] = got[0][1]
            continue
        words = [_word(c.get('result')) for _, c in got]
        word = words[([i for i, w in enumerate(words) if w in ('PASS', 'FAIL')] or [-1])[-1]]
        same = [f'{env} {", ".join(c.get("ids") or [])}'.strip() for (env, c), w in zip(got, words) if w == word and word in ('PASS', 'FAIL')]
        rest = [f'{env}: {w.lower()} ({", ".join(c.get("ids") or [])})' + (f' — {c["why"]}' if c.get('why') else '') for (env, c), w in zip(got, words) if w != word or not same]
        out[rid] = {'result': word + (f' ({" + ".join(same)})' if same else '') + ''.join(f' · {x}' for x in rest), 'ids': [i for _, c in got for i in c.get('ids') or []],
                    'evidence': '<br>'.join(f'**{env}** ' + (c.get('evidence') or c.get('why') or 'none') for env, c in got)}
    return out


def run_gaps(md, cells, earlier=()):
    """Human-doc rows no check of a run covers and no earlier published run (earlier: their records) covered (pokey finalize refuses them)."""
    filled = _runs_cells(md, list(earlier) + [{'cells': cells or {}}])
    return [rid for rid, *_ in _table_rows(md)[0] if rid not in filled]


def sample_run_doc(tmp):
    """Report adapter selftests: a human doc whose T1 row an env run filled from checks V1 (screen) + V2 (case), and whose T2 row
    keeps that run's PASS (V3) after a later local run left it NOT TESTED -> its path."""
    body = '# Testing: X\n\n| # | Steps | Expected | Result | Evidence |\n|---|---|---|---|---|\n| T1 | open a | a shown | | |\n| T2 | open b | b shown | | |\n'
    cells = {'V1': {'result': 'PASS', 'evidence': '![V1: List](https://img/v1.png "260")', 'screen': 'T1 list'},
             'V2': {'result': 'PASS', 'evidence': '`GET /a -> 200 · po: X1` [Resp](https://f/v2)', 'case': 'T1'},
             'V3': {'result': 'PASS', 'evidence': '`GET /b -> 200`', 'case': 'T2'}}
    p = os.path.join(tmp, 'run-doc.md')
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write(_table_rows(body, _runs_cells(body, [{'label': 'stg', 'cells': cells}, {'label': 'local', 'cells': {'T2': {'result': 'NOT TESTED', 'why': 'read-only'}}}]))[1])
    return p


NO_RUN = re.compile(r'(?is)\s*(|[—–-]|(n/?a|not[ _]tested([ _]local)?|untested|out[ _]of[ _]scope|skip(ped)?|pending|blocked)\b.*)')
EVIDENCE_LINK = re.compile(r'(?i)https?://|!\[|<img\b')
# a waiver, not data; same regex: pokey.py $preEx
PRE_EXISTING = re.compile(r'(?i)\b(known|ignored?|waived?|accepted|not (our|my|this)|out of scope)\b.{0,40}pre-?existing|pre-?existing\b.{0,30}\b(bug|defect|issue|'
                          r'failure|error|overlap|problem|broken|behaviou?r)|\b(unrelated to|not caused by) (this|the) (change|task)\b')
RAN = re.compile(r'(?i)^[\W_]*(pass|not[ _]tested[ _]local)')   # a Result that ran (markup allowed)
THRESHOLD = re.compile(r'(?i)(>=|<=|[<>≥≤=]|\b(at least|at most|max|min)\b)\s*\d')   # a measured Expected
# a quality to measure: a word after a requirement cue or a bound with a unit; qa.qualityWords overrides ('' = off)
QUALITY = (r'(?i)\b(must|should|needs? to|has to|to be|so that|make[sd]?)\W+(\w+\W+){0,3}?(?P<w>fast(er)?|instant(ly)?|prominent|eye-catching|shiny|noticeable|'
           r'readable|legible)\b|(?:<|<=|≤|under|within|below|less than|at most)\s*(?P<n>\d+(?:\.\d+)?)\s*(?:ms|s|sec\w*|min\w*|px|%)(?!\w)')


def split_rows(md, prior=()):
    """AI doc case rows -> (fresh, earlier): earlier = a row unchanged from a published round (any agent's), grandfathered."""
    rows, seen = _table_rows(md, full=True)[0], {r for p in prior for r in _table_rows(p, full=True)[0]}
    return [r for r in rows if r not in seen], [r for r in rows if r in seen]


def _warn_earlier(where, earlier):
    """One WARN line per rule earlier rows break: they never block the caller's round."""
    for rule, ids in earlier.items():
        if ids:
            print(f'WARN {where}: {len(ids)} earlier row(s) {rule} ({", ".join(ids[:8])}{" ..." if len(ids) > 8 else ""}): grandfathered;'
                  ' their owner fixes them in a later round', file=sys.stderr)


def own_part(md, name):
    """QUALITY's text: the heading naming the task ('### X2 — <name>') to the next of its level, + checklist lines; else all."""
    nm, ls = (lambda s: re.sub(r'^\S+ [—–-] ', '', re.sub(r'[\s*_`\\]+', ' ', s or '').strip().lower())), (md or '').split('\n')
    hs, n = [(i, len(m[1]), nm(m[2])) for i, ln in enumerate(ls) if (m := re.match(r'\s*(#+)\s+(.*)', ln))], nm(name)
    hit = max(((h == n, len(h), i, lv) for i, lv, h in hs if len(n) > 8 and len(h) > 8 and (n in h or h in n)), default=None)
    hit = hit and hit[2:]
    if not hit:
        return md or ''
    end = next((i for i, lv, _ in hs if i > hit[0] and lv <= hit[1]), len(ls))
    return '\n'.join(ls[hit[0]:end] + [ln for ln in ls[:hit[0]] + ls[end:] if re.match(r'\s*[-*] \[[ xX]\]', ln)])


def case_gaps(ai_md, human_md=None, task_md='', prior=(), where='testing-ai', human_prior=(), tid='', skip=()):
    """AI doc rule breaks of the rows this round adds or changes (earlier rows and checks: WARN only), each naming its fix;
    with the human doc and task: a human check no AI row ran, a NOT_TESTED_LOCAL row no check carries, an unmeasured quality. -> [str]"""
    qa, out = CFG.get('qa') or {}, []
    rows, earlier = split_rows(ai_md, prior)
    passed = lambda r: (m := RAN.match(r or '')) and m.group(1).lower() == 'pass'
    local = lambda r: (m := RAN.match(r or '')) and m.group(1).lower() != 'pass'
    pre_of = lambda rs: [i for i, r, _, _ in rs if passed(r) and PRE_EXISTING.search(r)]
    old = {'waive a failure as pre-existing': pre_of(earlier)}
    if pre := pre_of(rows):
        out.append(f'row(s) {", ".join(pre)} waive a failure as pre-existing: a case here is the task\'s own check: FAIL it, fix it'
                   ' (only a step outside the doc can be pre-existing)')
    for d in qa.get('notLocal') or []:
        try:
            hit_of = lambda rs: [i for i, r, _, text in rs if passed(r) and re.search(d.get('match') or '(?!)', f'{i} | {text}', re.I)]
            hit, old[f'PASS on {d.get("name")} (qa.notLocal)'] = hit_of(rows), hit_of(earlier)
        except re.error as e:
            raise SystemExit(f'kit.local.json qa.notLocal {d.get("name")!r}: match is no regex ({e}): fix it')
        if hit:
            out.append(f'row(s) {", ".join(hit)} PASS on {d.get("name")}, not run locally (qa.notLocal; a stub proves nothing):'
                       ' NOT_TESTED_LOCAL naming the stub; the deployed run tests its human check')
    mx, norm = qa.get('matrix') or {}, lambda v: re.sub(r'[^a-z0-9.]+', '-', str(v).lower()).strip('-')
    want = [(k, str(v)) for k in ('viewports', 'fontScales', 'themes') for v in mx.get(k) or []]
    ui = lambda t: re.search(r'!\[|<img\b|\.(png|jpe?g)\b', t, re.I)
    if want and (ui(ai_md) if not prior else any(ui(' | '.join(r)) for r in rows + earlier)):
        toks = set(re.split(r'[\s,;_|()]+', ' '.join(re.findall(r'(?im)\bMatrix:(.*)$', ai_md)).lower()))   # values or matrix() tags
        miss = [v for k, v in want if norm(v) not in toks and not (k == 'fontScales' and 'f' + norm(v) in toks)]
        fresh_ui = not prior or any(ui(' | '.join(r)) for r in rows)
        if miss and fresh_ui:   # the cases and the exact line: 9 refusals listed values only
            cases = [r[0] for r in (rows if prior else rows + earlier) if r[0] and ui(' | '.join(r))]
            line = ', '.join(('f' if k == 'fontScales' else '') + norm(v) for k, v in want)
            out.append(f'UI cases miss qa.matrix value(s) {", ".join(miss)} (case(s) {", ".join(cases) or "with screenshots"}): run each'
                       f' per variant (lib/browser.py matrix()), then add this line under the cases table: "Matrix: {line}"')
        elif miss:
            old[f'are UI cases missing qa.matrix value(s) {", ".join(miss)}'] = [r[0] for r in earlier if ui(' | '.join(r))]
    _warn_earlier(where, old)
    if human_md is not None:
        hnew, hold = split_rows(human_md, human_prior)
        hid = [r[0] for r in hnew + hold if r[0] and r[0] != '#']
        has = lambda h, i: re.search(rf'(?<![\w-]){re.escape(h)}(?![\w-])', i)   # the AI row's # cell names it: "A3 (T2)"
        ran = [h for h in hid if any(has(h, i) and RAN.match(r or '') for i, r, _, _ in rows + earlier)]
        _warn_earlier(where, {'are human checks no AI row ran': [r[0] for r in hold if r[0] not in ran]})
        if wait := [r[0] for r in hnew if r[0] in skip and r[0] not in ran]:   # another agent's: its finish runs them
            print(f'[{where}] human check(s) {", ".join(wait)} belong to other agents: WAIT', file=sys.stderr)
        if unran := [r[0] for r in hnew if r[0] and r[0] != '#' and r[0] not in ran and r[0] not in skip]:
            add = ', '.join(f'{{"id": "A<n>", "type": "positive", "check": "{h}", ...}}' for h in unran)
            out.append(f'human check(s) {", ".join(unran)} have no AI row that ran them: the loop runs each'
                       ' (its AI row\'s # cell names it: "A3 (T2)")' + (f'; devtools.py cases add {tid} with case(s) {add}, cases result once run,'
                       f' then devtools.py doc "<title>" cases --key {tid}:testing-ai' if tid else ''))
        orphan = [i for i, r, _, _ in rows if local(r) and not any(has(h, i) for h in hid)]
        if orphan:
            out.append(f'row(s) {", ".join(orphan)} are NOT_TESTED_LOCAL but no human check carries them:'
                       ' add one (the deployed run is its only test), named in the # cell')
    words = qa.get('qualityWords', QUALITY)
    if words:
        try:
            found = list(re.finditer(words, task_md or ''))
        except re.error as e:
            raise SystemExit(f'kit.local.json qa.qualityWords is no regex ({e}): fix it, or "" to turn the check off')
        stem = lambda w: re.sub(r'(er|ly)$', '', w.lower())
        terms = {(g.get('n') or stem(g.get('w') or m.group(0))) for m in found for g in [m.groupdict()]}
        miss = sorted(t for t in terms if not any(re.search(rf'(?<![\w.]){re.escape(t)}', text.lower()) and THRESHOLD.search(text) for *_, text in rows + earlier))
        if miss and QUALITY_OK:
            print(f'[{where}] --quality-ok waives {miss}: {QUALITY_OK}', file=sys.stderr)
        elif miss:
            out.append(f'the task states {", ".join(repr(t) for t in miss)}: add a case per term measuring it, a threshold in'
                       ' Expected (contrast() >= 3, layout_issues() count = 0, p95 of 5 runs <= the bound)')
    return out


def bare_evidence(rows):
    """Ids of rows with a Result but no evidence a reader can open (a link, an inline image): a test name or 'same' proves nothing."""
    return [i for i, r, e in rows if not NO_RUN.fullmatch(r or '') and not EVIDENCE_LINK.search(e or '')]


def rows_by_owner(tid, ids, me, spec=None):
    """(mine, {other agent: ids}) by the cases spec's `by`; untagged or no caller: mine."""
    c, theirs = (spec if spec is not None else (state_read(task_file(tid)) or {}).get('cases') or {}) if me else {}, {}
    by = {str(e.get('id')): e['by'] for e in c.get('cases') or [] if isinstance(e, dict) and e.get('by')}
    for i in ids:
        if (o := by.get(re.sub(r'\s*\(.*$', '', str(i)))) and o != me:
            theirs.setdefault(o, []).append(i)
    return [i for i in ids if not any(i in v for v in theirs.values())], theirs


def _round_rows(md):
    """The first cells (round numbers) of the AI doc's Rounds table; None without one."""
    m = ROUNDS_TABLE.search(md or '')
    return None if not m else [_cells(l)[0] for l in m.group(1).splitlines() if l.strip()]


def _after(a, b):
    """Record a (round or run) is newer than b: by seq, else by minute."""
    return a['seq'] > b['seq'] if 'seq' in a and 'seq' in b else a['at'] >= b['at']


def _compose(title, rounds, runs=(), kind=''):
    """Newest version on top (Result / Evidence from env runs newer than it; a fix round after a run starts empty), then env
    runs and earlier rounds newest first under dated headings, each whole; the human doc keeps only rounds an env run tested, the
    rest one 'Replaced drafts (not tested): <dates>' line; one round, no run = unchanged. -> (text, ext)"""
    top = rounds[-1]
    if runs and top['ext'] == '.md' and _after(runs[-1], top):
        top = dict(top, body=_table_rows(top['body'], _runs_cells(top['body'], [r for r in runs if _after(r, top)]))[1])   # every run of this version
    ran = {max(i for i, r in enumerate(rounds) if i == 0 or _after(u, r)) for u in runs}   # each run tested the newest round before it
    shown = [i for i in range(len(rounds) - 1) if kind != 'testing-doc' or i in ran]
    days = sorted({rounds[i]['at'][:10] for i in range(len(rounds) - 1) if i not in shown})
    note = f'Replaced drafts (not tested): {", ".join(days)}' if days else ''
    secs = [(f'{r["label"] or "env"} run {r["at"]}', r) for r in reversed(runs)]
    secs += [(f'Round {i + 1} — {rounds[i]["at"]}{" " + rounds[i]["label"] if rounds[i]["label"] else ""}', rounds[i]) for i in reversed(shown)]
    if not secs and not note:
        return top['body'], top['ext']
    if any(r['ext'] == '.html' for r in [top] + [r for _, r in secs]):
        h = lambda r: _body_of(r['body'] if r['ext'] == '.html' else md_to_html(r['body']))
        body = h(top) + (f'<p>{html.escape(note)}</p>' if note else '') + ''.join(f'<h2>{html.escape(n)}</h2>{h(r)}' for n, r in secs)
        return f'<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title></head><body>{body}</body></html>', '.html'
    return top['body'].rstrip() + ''.join(f'\n\n{x}' for x in ([note] if note else []) + [f'## {n}\n\n{_demote(r["body"]).strip()}' for n, r in secs]) + '\n', '.md'


# ---- testing-doc quality (owner 2026-12-10): a tester starts, finds and judges every check from the doc alone
HEAD_NEED = ('Environment', 'Logins', 'Test data')   # the human doc's header rows (cases spec environment, logins, testData)
BLANK = re.compile(r'(?i)\s*(?:[—–-]|n/?a|tbd|todo|\?)?\s*')
NONE_DATA = re.compile(r'(?i)\s*(?:[—–-]|n/?a\b.*|none\b.*|no\s+(?:test\s+)?(?:data|records?|setup)\b.*)?\s*')
NAV_PATH = re.compile(r'[^\s>›»→]\s*(?:>|›|»|→)\s*[^\s>›»→]')   # step 1: Menu > Screen > Tab
DATA_NEED = re.compile(r'(?i)\b(?:open|pick|select|choose|find|use)\s+(?:an?|the|any)\s+(?:[\w-]+\s+){0,2}?(?:with|that has|that have|which has|whose|having)\b|\ban?\s+(?:existing|charged|paid|cancell?ed|archived|'
                       r'completed|failed|refused|returned|delivered|expired)\b')   # a check that starts from a record of some kind
UI_NOUN = r'(?:tabs?|tables?|buttons?|columns?|modals?|dialogs?|menus?|pages?|screens?|sections?|fields?|lists?|panels?|cards?|links?)'
LABEL_RX = (re.compile(r'(?<![\w\'])(?<!type )(?<!enter )(?<!paste )(?<!fill in )(?<!search for )[\'"“‘]([^\'"“”‘’\n|]{2,80}?)[\'"”’](?!\w)', re.I),   # typed input is no label
            re.compile(r'\b([A-Z][\w&/-]*(?:[ \t]+[A-Z][\w&/-]*){0,3})[ \t]+' + UI_NOUN + r'\b'),
            re.compile(r'(?i:\b(?:click|tap|press|choose|select)\s+(?:on\s+)?(?:the\s+)?)([A-Z][\w&/-]*(?:[ \t]+[A-Z][\w&/-]*){0,3})'))
LEAD_WORD = re.compile(r'(?i)^(?:(?:the|a|an|menu|tab|screen|page|open|go to|click|tap|then|in|on|from|under|check|verify|see|shows?|confirm|find|scroll to|look at)\s+)+')
UI_CASE = re.compile(r'(?i)!\[|<img\b|\.(png|jpe?g|webp|gif)\b|\b(screenshot|browser|on screen|clicks?|taps?)\b')   # an AI case run in the UI
LABEL_FILES = re.compile(r'(?i)(^|/)(i18n|l10n|locales?|langs?|translations?|messages)(/|[._-])|\.(po|resx|strings|arb)$|(^|/)res/values[^/]*/strings\.xml$')
UI_GLOBS = [':(icase)' + p for p in ('*.vue', '*.tsx', '*.jsx', '*.ts', '*.js', '*.html', '*.htm', '*.cshtml', '*.razor', '*.svelte', '*.xml', '*.dart',
            '*.po', '*.resx', '*.strings', '*.arb', '*i18n*', '*l10n*', '*locale*', '*lang/*', '*langs/*', '*messages*', '*translations*')]   # an unchanged repo's screen text
_UIF = {}


def _check_rows(md):
    """The human doc's check rows [(id, steps, expected)] by the '#', '*step*' and '*expect*' columns."""
    out, cols = [], None
    for line in md.split('\n'):
        c = _cells(line) if line.lstrip().startswith('|') else None
        low = [x.lower() for x in c] if c else []
        if c and '#' in low and any('step' in x for x in low):
            cols = (low.index('#'), next(i for i, x in enumerate(low) if 'step' in x), next((i for i, x in enumerate(low) if 'expect' in x), -1))
        elif c and cols and not re.fullmatch(r'[\s|:-]+', line) and len(c) > max(cols):
            out.append((c[cols[0]], c[cols[1]], c[cols[2]] if cols[2] >= 0 else ''))
        elif not c:
            cols = None
    return out


def _step1(steps):
    """A steps cell's first step ('1. A > B 2. C' -> 'A > B')."""
    return re.split(r'(?:<br>|\s)\s*2[.)]\s', re.sub(r'^\s*1[.)]\s*', '', steps or ''), maxsplit=1)[0].strip()


def _labels(steps, expected):
    """Screen labels a check names: quoted text, a Capitalised name before a UI noun or after click, step 1's path parts."""
    found = [m.group(1) for rx in LABEL_RX for t in (steps, expected) for m in rx.finditer(t or '')]
    if NAV_PATH.search(s1 := _step1(steps)):
        found += [re.sub(r'\s+' + UI_NOUN + r'$', '', p.strip(' .:*`'), flags=re.I) for p in re.split(r'[>›»→]', s1.split(':', 1)[0])]   # the path only
    out = [LEAD_WORD.sub('', x.strip(' .:*`')).strip() for x in found]
    return list(dict.fromkeys(x for x in out if len(x) > 1 and not re.search(r'\d|[{}<>]', x)))


def ui_facts(tid):
    """The task's changes over its loop worktree and tracked MRs (repos[].checkout at the MR head, else the host's change
    list), the other repos[] at origin/<target> -> {'ui': changed UI files, 'has': label -> True / False / None (no app
    text readable: unchecked)}."""
    if tid in _UIF:
        return _UIF[tid]
    git = lambda g, *a: subprocess.run(['git', '-C', g, *a], capture_output=True, text=True, encoding='utf-8', errors='replace')
    srcs, ui, text, partial = [], [], [], False
    local_pass(tid)
    last = getattr(local_pass, 'last', None) or {}
    if (d := str(last.get('dir') or '')) and os.path.isdir(d):
        srcs.append((d, f'origin/{target_of(d) or "main"}', str(last.get('head') or '') or 'HEAD'))
    host, loop = host_kind(GITLAB_HOST), bool(srcs)
    for ref in ((read_tracking().get('tasks') or {}).get(tid) or {}).get('mrs') or []:
        if not (r := _norm_ref(ref)) or not isinstance(m := _host('mr.get', type=host, repo=_ref_path(host, r[0]), n=r[1]), dict) or not m.get('sha'):
            continue
        if loop and m.get('merged_at') and _at_time({'at': m['merged_at']}) < _at_time(last):   # merged before this round's loop: an earlier round's MR (!7214)
            continue
        co = next((x.get('checkout') for x in CFG.get('repos') or [] if isinstance(x, dict) and r[0] in [x.get('name')] + list(x.get('aliases') or [])), '')
        if co and os.path.isdir(co):
            git(co, 'fetch', '-q', 'origin', m.get('target_branch') or 'main', m.get('source_branch') or '')
            if not git(co, 'cat-file', '-e', f'{m["sha"]}^{{commit}}').returncode:
                srcs.append((co, f'origin/{m.get("target_branch") or "main"}', m['sha']))
                continue
        ch, partial = _host('mr.changes', type=host, repo=_ref_path(host, r[0]), n=r[1]), True   # this repo's app text unreadable
        for c in (ch.get('changes') if isinstance(ch, dict) else None) or []:
            f = str(c.get('new_path') or '')
            ui += [f] if UI_FILES.search(f) else []
            text += [ln[1:] for ln in str(c.get('diff') or '').split('\n') if ln.startswith('+')] if UI_FILES.search(f) or LABEL_FILES.search(f) else []
    trees = []
    for g, base, head in dict.fromkeys(srcs):
        files = [f for f in git(g, 'diff', '--name-only', f'{base}...{head}').stdout.splitlines() if f.strip()]
        ui += [f for f in files if UI_FILES.search(f)]
        if lf := [f for f in files if UI_FILES.search(f) or LABEL_FILES.search(f)][:200]:
            text += [ln[1:] for ln in git(g, 'diff', '-U0', f'{base}...{head}', '--', *lf).stdout.split('\n') if ln.startswith('+')]
        trees.append((g, head, []))
    common = lambda g: os.path.normcase(git(g, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.strip())
    seen = {common(g) for g, _, _ in trees}
    for r in (CFG.get('repos') or []) if trees or partial else []:   # a backend-only change: its labels live in an unchanged repo
        co, tb = (r.get('checkout') or '', f'origin/{r.get("target") or "main"}') if isinstance(r, dict) else ('', '')
        if co and os.path.isdir(co) and (c := common(co)) not in seen and not git(co, 'rev-parse', '-q', '--verify', tb + '^{commit}').returncode:
            seen.add(c); trees.append((co, tb, UI_GLOBS))   # its UI and text files only: a backend string is no screen label
    ere = lambda s: '[[:space:]]+'.join(''.join('\\' + ch if ch in '.[]()*+?{}|^$\\' else ch for ch in w) for w in s.split())
    memo = {}

    def has(label):   # the label as a whole string or element text: 'Label', "Label", >Label<
        if label in memo:
            return memo[label]
        if any(re.search(r'[\'"`>]\s*' + r'\s+'.join(map(re.escape, label.split())) + r'\s*[\'"`<]', t, re.I) for t in text) or \
                any(not git(g, 'grep', '-q', '-i', '-E', '-e', '[\'"`>][[:space:]]*' + ere(label) + '[[:space:]]*[\'"`<]', h, '--', *pg).returncode for g, h, pg in trees):
            memo[label] = True
        else:
            memo[label] = False if trees and not partial else None
        return memo[label]
    _UIF[tid] = {'ui': list(dict.fromkeys(ui)), 'has': has}
    return _UIF[tid]


def _needs_data(md):
    """True when the human doc's Test data row names data or a check starts from a record of some kind."""
    td = re.search(r'(?im)^\|\s*Test data\s*\|([^|\n]*)\|', md)
    return bool(td and not NONE_DATA.fullmatch(td.group(1))) or any(DATA_NEED.search(s) for _, s, _ in _check_rows(md))


def human_doc_gaps(body, prior=(), scope=''):
    """The human doc's quality gaps, each naming its fix (testing.md "Test cases"): empty header cells; a check whose step 1 is no
    Menu > Screen > Tab path; data the checks need with no numbered creation steps under "Before you start"; a screen label
    no changed UI file or app text holds (where readable; a value Test data or "Before you start" creates is data). Rows a
    published round holds (prior) are judged once."""
    out, fresh = [], {r[0] for r in split_rows(body, prior)[0]}
    head = {k: m.group(1) if (m := re.search(r'(?im)^\|\s*' + re.escape(k) + r'[^|\n]*\|([^|\n]*)\|', body)) else '' for k in HEAD_NEED}
    if empty := [k for k, v in head.items() if BLANK.fullmatch(v)]:
        out.append(f'header cell(s) {", ".join(empty)} empty: the test env, the login role (never a password), the records to use or "none"')
    rows = [r for r in _check_rows(body) if r[0] in fresh and 'no ui trigger' not in r[1].lower()]
    if nav := [i for i, s, _ in rows if not NAV_PATH.search(_step1(s))]:
        out.append(f'check(s) {", ".join(nav)}: step 1 is no path to the screen: "1. <Menu> > <Screen> > <Tab>: ..." with the labels the app shows')
    sec = re.search(r'(?ims)^#+\s*(?:Before you start|Test data|Setup)[^\n]*\n(.*?)(?=^#+\s|\Z)', body)
    if _needs_data(body) and not (sec and re.search(r'(?m)^\s*\d+[.)]\s+\S', sec.group(1))):
        out.append('the checks need data but "Before you start" has no numbered steps creating it: "1. <Menu> > <Screen>: create <record> named \'<value>\' with status <Value>", one per record')
    src = head['Test data'] + '\n' + (sec.group(1) if sec else '')   # the values it creates: quoted names, status / named values
    made = {v.strip().lower() for v in re.findall(r'(?<![\w\'])[\'"“‘`]([^\'"“”‘’`\n|]{2,80}?)[\'"”’`](?!\w)', src)} | \
           {v.lower() for v in re.findall(r'(?i)\b(?:status|state|named|called)(?:\s*[:=]\s*|\s+(?:to|as|is|of)\s+|\s+)((?-i:[A-Z])[\w-]*(?:[ \t]+(?-i:[A-Z])[\w-]*){0,3})', src)}
    data = lambda x: x.lower() in made   # a whole created value ('Acme Ltd', 'Delivered'), never a word in a sentence
    has = ui_facts(scope)['has'] if scope and rows else None
    miss = [(i, x) for i, s, e in rows for x in _labels(s, e) if has and not data(x) and has(x) is False]
    if miss:
        out.append('label(s) ' + ', '.join(f'{i} {x!r}' for i, x in miss) + ' not found in the changed UI / text files or the app at the MR head:'
                   ' name each screen, tab, column and button exactly as the app shows it (a value the setup creates: quote it in Before you start)')
    return out


def ai_doc_gaps(ai_md, human_md, tid):
    """The AI doc against the change: a UI change needs a UI case (run in the browser, a screenshot); checks that need data need
    a Setup naming it (ids), never "n/a". No AI doc: no gaps (process.docs decides whether one is due)."""
    if not (ai_md or '').strip():
        return []
    out, ui = [], ui_facts(tid)['ui'] if tid and human_md and _check_rows(human_md) else []
    if ui and not any(UI_CASE.search(' | '.join(r)) or (tid and re.search(r'(?i)(?:^|\|)\s*UI\s*\|\s*waiv', ' | '.join(r)) and _loop_waived(tid)) for r in _table_rows(ai_md, full=True)[0]):
        out.append(f'UI files changed ({", ".join(ui[:3])}{" ..." if len(ui) > 3 else ""}) but the AI doc has no UI case: run each human check'
                   ' it names in the browser (pokey), a screenshot as its evidence (loop waived: a row "UI | waived, <person> checks on staging")')
    if human_md and _needs_data(human_md) and any(not re.search(r'\b(?:[A-Za-z]{1,8}[-#]?\d+|\d{3,})\b', m) for m in re.findall(r'(?im)^\s*Setup[^:\n]*:\s*(?:n/?a|none)\b(.*)$', ai_md)):   # ids named after it: not empty (!9665)
        out.append('the AI doc says "Setup: n/a" but the human checks need data: name the records the loop created (ids) and their cleanup')
    return out


def quality_waived(where, gaps, key='', quiet=False):
    """--quality-ok on finish or doc: the gaps printed and logged, never silent (quiet: a pre-check whose publish logs them); True when waived."""
    if gaps and QUALITY_OK and not quiet:
        print(f'[{where}] --quality-ok waives: {"; ".join(gaps)} ({QUALITY_OK})', file=sys.stderr)
        kitlog('calls', 'quality-override', {'key': key or where, 'gaps': gaps, 'reason': QUALITY_OK})
    return bool(gaps and QUALITY_OK)


QUALITY_LINE = '**Quality check waived (--quality-ok):**'


def quality_line(body, kind):
    """--quality-ok on a testing doc (finish or doc, any route): its reason as the last line, once (the reader sees who checks)."""
    return body.rstrip('\n') + f'\n\n{QUALITY_LINE} {QUALITY_OK}\n' if QUALITY_OK and kind in ('testing-doc', 'testing-ai') and QUALITY_LINE not in body else body


def merge_quality_gap(tid, iid):
    """ai_doc_gaps at merge over the task's published docs (a doc --key route never ran finish); the AI doc's waiver line passes."""
    ai, hd = (((_pub_read(f'{tid}:{k}').get('rounds') or [{}])[-1].get('body') or '') for k in ('testing-ai', 'testing-doc'))
    if not (q := ai_doc_gaps(ai, hd, tid)):
        return ''
    pr = _pub_read(f'{tid}:testing-ai')
    if QUALITY_LINE in ai or (pr.get('qualityWaived') and pr.get('waivedRounds') == len(pr.get('rounds') or [])):   # the AI doc's own waiver only (a human doc's waiver is for its own gaps); recorded when the doc is not published (steps.docs.testing-ai off)
        print(f'[merge] !{iid}: AI doc gaps waived by its published line: {"; ".join(q)}', file=sys.stderr)
        return ''
    return (f'!{iid}: task {tid}\'s AI doc: {"; ".join(q)}. Fix it (devtools.py doc "<title>" <ai.md> --key {tid}:testing-ai), or waive:'
            f' the same doc command with --quality-ok "<why; who checks it>" (logged); merge again\nNOT_MERGED')


def _check_doc(kind, scope, path, body, prior=(), quiet=False):
    """testing-doc (human, positive cases, after the loop PASS) / testing-ai (the loop record, every case): their tables;
    row rules judge only rows no published round holds (prior), so one agent's round passes on a shared doc."""
    if GOALS_MARK.search(body):
        raise SystemExit(f'{path} is the local goals file (templates.md "Test cases"): never published; publish the AI doc'
                         ' (`doc "<title>" cases --key <task>:testing-ai`) and, after the loop PASS, the human doc. Nothing was published.')
    hh = human_head()
    tb, name, tpl = (CHECKS_TABLE if hh == HUMAN_HEAD else re.compile(r'(?im)^\|\s*' + r'\s*\|\s*'.join(map(re.escape, hh)) + r'\s*\|'), '| ' + ' | '.join(hh) + ' |', 'Human testing doc') if kind == 'testing-doc' else \
        (AI_TABLE, '| # | Type | Steps / API call + payload | Expected | Result | Evidence |', 'Testing doc (AI)')
    tb = next((re.compile(d['headerRx']) for d in docs() if d['key'] == kind and d['headerRx']), tb)   # process.docs[].headerRx
    if not tb.search(body):
        want = name.strip('| ').split(' | ')
        hit = lambda r: {c.strip().lower() for c in r.strip('|').split('|')} & {c.lower() for c in want}
        rows = [ln.strip() for ln in body.splitlines() if re.match(r'\s*\|.*\|\s*$', ln) and not re.match(r'\s*\|[\s:|-]+\|\s*$', ln)]
        have = max(rows, key=lambda r: len(hit(r)), default='')
        miss = [c for c in want if c.lower() not in hit(have)] if len(hit(have)) >= 2 else []
        raise SystemExit(f'{path} has no case table "{name}" (templates.md "Test cases")'
                         + (f'; its closest table header "{have}" lacks {", ".join(miss)}: rename the cell(s) to the expected text' if miss else '')
                         + '. Nothing was published.')
    neg = re.search(r'(?im)^\|[^\n]*\|\s*negative\s*\|', body)
    if kind == 'testing-doc' and neg:
        raise SystemExit(f'{path} has a negative row: the human doc holds positive cases only; negative ones go in the AI doc. Nothing was published.')
    if kind == 'testing-doc' and (re.search(r'!\[', body) or any(r or e for _, r, e in _table_rows(body)[0])):
        raise SystemExit(f'{path} has evidence or results: the human doc ships with Result / Evidence empty; a deployed-env run fills them'
                         ' (local evidence lives in the AI doc). Nothing was published.')
    if kind == 'testing-doc' and (api := [r[0] for r in split_rows(body, prior)[0] if API_WORDS.search(r[3])]):
        raise SystemExit(f'{path}: row(s) {", ".join(api)} name an API call or endpoint: a human check says what a person clicks or types and'
                         ' what they see on screen (templates.md "Test cases"). Nothing was published.')
    if kind == 'testing-ai':
        if not neg:
            raise SystemExit(f'{path} has no negative row: the AI doc covers every positive and negative case (templates.md "Test cases"). Nothing was published.')
        fresh, earlier = split_rows(body, prior)
        _warn_earlier(f'{scope}:{kind}', {'lack an Evidence link': bare_evidence([r[:3] for r in earlier])})
        bare, theirs = rows_by_owner(scope, bare_evidence([r[:3] for r in fresh]), me_agent())
        if theirs:
            print(f'[{scope}:{kind}] WARN rows without Evidence of other agents: {theirs}', file=sys.stderr)
        if bare:
            raise SystemExit(f'{path}: row(s) {", ".join(bare)} have a Result but no Evidence link: upload the proof (devtools.py evidence),'
                             ' put its link or inline image in the cell, never a bare file or test name. Nothing was published.')
        gaps = case_gaps(body, prior=prior, where=f'{scope}:{kind}')
        if gaps:
            raise SystemExit(f'{path}: ' + '; '.join(gaps) + '. Nothing was published.')
        return   # published every loop round: it is the loop's record
    ok, ev = local_pass(scope)
    if not ok and loop_gate(f'{scope}:{kind}', ev):
        raise SystemExit(f'{kind} of {scope} refused: its local test loop is {"at " + repr(ev) if ev else "not recorded"}, not PASS.'
                         f' Run the loop until every case passes, then `crafty.py checkpoint -Step loop -Item {scope} -Evidence "round <n> PASS"`.'
                         ' Nothing was published.')
    if (gaps := human_doc_gaps(body, prior, scope)) and not quality_waived(f'{scope}:{kind}', gaps, quiet=quiet):
        raise SystemExit(f'{path}: ' + '; '.join(gaps) + ' (testing.md "Test cases"; --quality-ok "<why; who checks it instead>" waives, logged). Nothing was published.')


def publish_gates(key, path, body, run=None, quiet=False):
    """A publish's refusals before any write (finish runs both docs' first, quiet): testing docs' _check_doc, sections, code."""
    scope, _, kind = key.rpartition(':')
    if kind in ('testing-doc', 'testing-ai') and run is None:
        _check_doc(kind, scope, path, body, [r['body'] for r in _pub_read(key).get('rounds') or []], quiet)
    if path.lower().endswith('.md') and not PROSE_OK and (gaps := doc_section_gaps('qa-report' if run is not None else kind, body)):
        raise SystemExit(f'{path}: {kind} sections (templates.md "Writing standards"): {"; ".join(gaps)}. Nothing was published.')
    with contextlib.suppress(ImportError):   # docs.<kind>.code: a human doc carries no code (owner 2026-12-01)
        from kitbag import code_findings
        if path.lower().endswith('.md') and (cf := code_findings('qa-report' if run is not None else kind, body, 'gdoc')):
            if not CODE_OK:
                raise SystemExit(f'{path}: {"; ".join(cf)}. Nothing was published.')
            kitlog('calls', 'code-override', {'kind': kind, 'key': key, 'why': CODE_OK})


def publish(key, title, path, parent=None, mode=None, label='', run=None, run_id=''):
    """Publish or update by key: the first call creates the doc, later calls update it (append: a dated round on top; replace:
    the new text). run = {check id: {result, evidence, case, screen}} of a deployed-env run (pokey finalize on <task>:testing-doc):
    fills the human doc's Result / Evidence per row (_row_cells), adds the report as a dated '<env> run' section (run_id: replaces
    its own); no human doc yet -> published as <scope>:qa-report."""
    scope, _, kind = key.rpartition(':')
    if not scope or not kind:
        raise SystemExit(f'--key {key!r}: use <task or run>:<kind>, e.g. 86abc:testing-doc')
    with open(path, encoding='utf-8') as fh:
        body = fh.read()
    if run is not None and not _pub_read(key).get('rounds'):
        key, kind, run = f'{scope}:qa-report', 'qa-report', None
    body = body if run is not None else quality_line(body, kind)
    publish_gates(key, path, body, run)
    bare = bare_evidence([(i, (c or {}).get('result'), (c or {}).get('evidence')) for i, c in (run or {}).items()])
    if bare:
        print(f'[publish] {key}: run row(s) {", ".join(bare)} have a Result but no Evidence link or inline image', file=sys.stderr)
    if kind in ('testing-doc', 'testing-ai') and mode == 'replace':
        print(f'[publish] {key}: a testing doc keeps every round and run: --mode replace ignored', file=sys.stderr)
        mode = 'append'
    f = _pub_file(key)
    with locked(f):
        rec = _pub_read(key)
        rounds, runs = list(rec.get('rounds') or []), list(rec.get('runs') or [])
        if kind == 'testing-ai' and run is None:   # the loop history: appended, never rewritten
            had, have = _round_rows(rounds[-1]['body']) if rounds else None, _round_rows(body)
            if have is None and (not rounds or had is not None):
                raise SystemExit(f'{path} has no Rounds table "| Round | Date | Cases run | Result | Bugs found | Fix commit | Retest |" (templates.md'
                                 ' "Test cases"): one row per loop round. Nothing was published.')
            lost = [r for r in had or [] if r not in have]
            if lost:
                raise SystemExit(f'{path} dropped Rounds row(s) {", ".join(lost)} of the published doc: rounds are appended, earlier rows stay. Nothing was published.')
            if have is None:
                print(f'[publish] {key}: no Rounds table (a doc from before it): add one from templates.md "Test cases"', file=sys.stderr)
        new = {'at': time.strftime('%Y-%m-%d %H:%M'), 'seq': time.time(), 'label': label, 'ext': os.path.splitext(path)[1].lower(), 'body': body,
               'src': os.path.normcase(os.path.abspath(path))}   # finish re-renders only a round that came from the cases spec
        stale = bool(rounds and runs) and _after(runs[-1], rounds[-1])
        if run is not None:
            runs = [r for r in runs if not (run_id and r.get('id') == run_id)] + [dict(new, cells=run, **({'id': run_id} if run_id else {}))]
            if rounds and (gap := run_gaps(rounds[-1]['body'], run, [r for r in runs[:-1] if _after(r, rounds[-1])])):
                print(f'[publish] {key}: row(s) {", ".join(gap)} no run covers stay empty', file=sys.stderr)
        elif kind in ('testing-doc', 'testing-ai') and rounds and rounds[-1]['body'] == body and not stale:
            pass   # same text again (finish after the last loop round): no new round
        else:
            rounds = (rounds if (mode or PUB_KINDS.get(kind, 'replace')) == 'append' else []) + [new]
        old = rec.get('rounds') or []   # v<n>: +1 per new text, never for the same text again
        ver = int(rec.get('ver') or len(old)) + (1 if rounds and rounds[-1] is new and (not old or old[-1].get('body') != body) else 0)
        title = doc_title(scope, kind, rec.get('title') or title, max(ver, 1))
        url = _render(key, rec, title, rounds, runs, parent)
        _pub_write(key, {**rec, 'key': key, 'title': title, 'ver': max(ver, 1), 'url': url, 'type': REPORT_TYPE,
                         'updated': new['at'], 'rounds': rounds, 'runs': runs})
    return url


DOC_KIND_NAMES = {'testing-goals': 'Testing goals', 'testing-doc': 'Testing doc', 'testing-ai': 'Testing doc (AI)', 'qa-report': 'QA report',
                  'spec': 'Spec', 'brief': 'Brief', 'retro': 'Retro', 'runbook': 'Runbook', 'video-analysis': 'Video analysis'}


def doc_title(scope, kind, title, ver):
    """A keyed task's doc (naming on): `<KEY> <Kind> v<n> — <outcome>` (kitbag.py naming make doc), the outcome from the task name;
    else the given title (old style: accepted one version, warned)."""
    k = task_key(scope)
    if not k:
        if naming_on() and not re.match(KEY_RX, str(title)):
            print(f'[publish] {scope}:{kind}: no kit key on {scope}: old-style title {title!r} kept (one version; tracker create keys new tasks)', file=sys.stderr)
        return title
    nm = re.sub(r'\s*\(was [^)]*\)\s*$', '', _KEYS.get(f'name:{scope}', ''))
    out = (nm[km.end():] if (km := re.match(KEY_RX, nm)) else nm).strip() or re.sub(rf'^\S+ v\d+ — ', '', str(title))   # make's clean drops an old [Type] Area: head
    return naming().make('doc', {'key': k, 'kind': DOC_KIND_NAMES.get(re.sub(r'-[0-9a-f]{8}$', '', kind), kind.replace('-', ' ').capitalize()), 'ver': ver, 'title': out})


def _render(key, rec, title, rounds, runs, parent=None):
    """Compose a key's rounds and runs and publish them over its earlier doc -> URL."""
    text, ext = _compose(title, rounds, runs, key.rpartition(':')[2])
    tg = doc_tags(key.rpartition(':')[0])
    text = with_tags(text, ext, tg) if naming_on() else text   # naming off: the doc as before
    out = os.path.join(kit_path('docs', create=True), re.sub(r'[^\w.-]+', '_', key) + ext)
    with open(out, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
    own = {'markdown': out, 'html': os.path.splitext(out)[0] + '.doc.html'}.get(REPORT_TYPE)   # kept types: one file per key, never per title
    url = make_doc(title, out, parent, rec.get('url') or own, tg, rec.get('tags') or ())
    rec['tags'] = tg   # the caller writes rec: the next publish nulls tags gone since
    if rec.get('url') and url != rec['url']:
        print(f'[publish] {key}: reports.type {REPORT_TYPE} could not update {rec["url"]} in place: new link {url}', file=sys.stderr)
    return url


def relayout(ref):
    """Republish a published doc (key <task or run>:<kind>, or its URL) from its record with the current layout: same rounds,
    runs and link, no new round."""
    key = ref
    if re.match(r'https?://', ref):
        did = (re.search(r'/d/([\w-]+)', ref) or [None, ref])[1]
        recs = [r for r in (state_read(p) or {} for p in glob.glob(os.path.join(kit_path('published', create=True), '*.json'))) if r.get('key') and did in str(r.get('url') or '')]
        if len(recs) != 1:
            sys.exit(f'relayout {ref}: ' + (f'{len(recs)} published records hold this link: pass its key' if recs else 'no published record holds this link (.state/published)'))
        key = recs[0]['key']
    with locked(_pub_file(key)):
        rec = _pub_read(key)
        if not rec.get('rounds'):
            sys.exit(f'relayout {key}: no published record (.state/published): publish it with devtools.py doc --key first')
        url = _render(key, rec, rec['title'], rec['rounds'], rec.get('runs') or [])
        _pub_write(key, {**rec, 'url': url, 'type': REPORT_TYPE, 'relaid':time.strftime('%Y-%m-%d %H:%M')})
    return url


def tag_kept(p, tags):
    """Tags in a kept doc's metadata (Markdown front matter, HTML meta keywords), old ones replaced."""
    with open(p, encoding='utf-8', newline='') as fh:
        t = fh.read()
    if p.lower().endswith(('.html', '.htm')):
        n, m = re.sub(r'<meta name="keywords" content="[^"]*">', '', t), f'<meta name="keywords" content="{html.escape(", ".join(tags))}">'
        n = n.replace('</head>', m + '</head>', 1) if tags else n
    else:   # front matter: its tags key replaced, other keys kept; JSON strings are YAML scalars
        fm = re.match(r'\A---\r?\n(?:(.*?)\r?\n)?---\r?\n', t, re.S)
        keep = '\n'.join(x for x in re.sub(r'(?m)^tags:.*(\r?\n[ \t-].*)*', '', (fm and fm[1]) or '').splitlines() if x.strip())
        line = 'tags: [' + ', '.join(json.dumps(x, ensure_ascii=False) for x in tags) + ']' if tags else ''
        body = '\n'.join(x for x in (keep, line) if x)
        n = ('---\n' + body + '\n---\n' if body else '') + t[fm.end() if fm else 0:]
    if n != t:
        with open(p, 'w', encoding='utf-8', newline='') as fh:
            fh.write(n)
    return p


ADAPTERS.setdefault('report', {})   # gdocs (Google Doc + Drive evidence): adapters/report_gdocs.py
def _markdown_selftest(expect, tmp, md):
    expect('markdown: kept in place, else in docs', make_doc('T', md, tmp) == md and make_doc('My T', md) == os.path.join(tmp, 'My-T.md'))
    png = os.path.join(tmp, 's.png')
    e1, e2 = make_evidence('T9 ev', [png]), make_evidence('T9 ev', [png], folder=os.path.join(tmp, 'T9-ev'))
    sp, cwd0 = os.path.join(tmp, 'T9-ev', 's.png'), os.getcwd()
    os.chdir(tmp)
    try:   # a relative parent: still a file URI
        e3 = make_evidence('R ev', [png], parent='.')
    finally:
        os.chdir(cwd0)
    expect('kept evidence: copied to <docs>/<name>/, file URIs, folder reused by key',
           os.path.isfile(sp) and e1['files']['s.png']['src'].startswith('file:') and e1['files']['s.png']['src'].endswith('/T9-ev/s.png')
           and e1['folderId'] == e2['folderId'] == os.path.join(tmp, 'T9-ev') and ADAPTERS['report']['html']['evidence'] is kept_evidence
           and e3['files']['s.png']['src'].startswith('file:'))
_html_selftest = lambda expect, tmp, md: expect('html: Markdown -> HTML, kept', '<h1>T</h1>' in open(make_doc('T', md, tmp), encoding='utf-8').read())

def _command_selftest(expect, tmp, md):
    globals()['RCFG'] = {'command': _q(sys.executable) + ' -c "import sys; print(\'https://w.ex/\' + sys.argv[1] + \'/\' + sys.argv[2])" {title} {tags}'}
    expect('command: {title} and {tags} (comma-joined) filled, last output = URL', make_doc('T1', md, tags=['wave-2', 'bug']) == 'https://w.ex/T1/wave-2,bug')


# adapter:report/markdown: the file, kept (an earlier publish: the same file); evidence beside it
ADAPTERS['report']['markdown'] = {'publish': lambda a: tag_kept(keep_doc(a['title'], a['path'], a['keep'], a.get('url')), a.get('tags') or []),
                                  'evidence': kept_evidence, 'tags': 'YAML front matter tags', 'selftest': _markdown_selftest}
# adapter:report/html: Markdown -> HTML (md_to_html), kept; evidence beside it
ADAPTERS['report']['html'] = {'publish': lambda a: tag_kept(keep_doc(a['title'], _html_of(a), a['keep'], a.get('url')), a.get('tags') or []),
                              'evidence': kept_evidence, 'tags': 'meta keywords', 'selftest': _html_selftest}


# adapter:report/command: reports.command {title} {path} {parent} {url} {tags} (earlier publish: update; tags comma-joined); last output word = URL
def _command(a):
    c = RCFG.get('command') or sys.exit('reports.type command needs reports.command')
    for k, v in (('title', a['title']), ('path', a['path']), ('parent', a['parent'] or a['keep'] or ''), ('url', a.get('url') or ''), ('tags', ','.join(a.get('tags') or []))):
        c = c.replace('{' + k + '}', _q(v))
    rc, so, se = kit_run(c, timeout=kit_param('reports.commandTimeoutSec'), param='reports.commandTimeoutSec', shell=True)
    u = (so.split() or [''])[-1]
    return u if u and not rc else sys.exit(f'reports.command failed (exit {rc}): {(so + se)[-300:]}')


# evidence (reports.evidence report, the default): the same org CLI family, reports.evidenceCommand; unset: the run folder, said once
def _command_evidence(a):
    if RCFG.get('evidenceCommand'):
        return _evidence_command(a)
    if not _command_evidence.said:
        _command_evidence.said = print('reports.type command: no reports.evidenceCommand, evidence stays in the run folder', file=sys.stderr) or True
    return {}
_command_evidence.said = False
ADAPTERS['report']['command'] = {'publish': _command, 'evidence': _command_evidence, 'tags': 'the {tags} placeholder', 'selftest': _command_selftest}
# adapter-end:report


# evidence store command: reports.evidenceCommand {name} {parent} {files} (each file quoted); prints '<file name> <URL>' per
# file, the URL last (a folder link line: 'folder <URL>'); a failure keeps the files in the run folder
def _evidence_command(a):
    c = RCFG.get('evidenceCommand') or sys.exit('reports.evidence command needs reports.evidenceCommand')
    c = c.replace('{name}', _q(a['name'])).replace('{parent}', _q(a.get('parent') or '')).replace('{files}', ' '.join(_q(f) for f in a['files']))
    rc, so, se = kit_run(c, timeout=kit_param('reports.evidenceTimeoutSec'), param='reports.evidenceTimeoutSec', shell=True)
    if rc:
        print(f'reports.evidenceCommand failed (exit {rc}): {(so + se)[-300:]}; evidence stays in the run folder', file=sys.stderr)
        return {}
    got = dict(ln.rsplit(None, 1) for ln in so.splitlines() if len(ln.rsplit(None, 1)) == 2)   # the URL last: a file name may hold spaces
    return {'folderLink': got.pop('folder', ''), 'label': a['name'], 'files': {k: {'src': v.strip(), 'link': v.strip()} for k, v in got.items()}}


# ---- artefact verbs: cases, spec, render (their renderers and the spec model: devtools_render.py, run here)
_part('render')


def cases_gaps(c):
    """A cases spec's shape errors (the doc gates judge the rendered text)."""
    ids = [x.get('id') for k in ('checks', 'qualities', 'unchanged') for x in c.get(k) or []]
    out = [f'case {x.get("id") or "?"}: type {x.get("type")!r} (one of {"/".join(CASE_TYPES)})' for x in c.get('cases') or [] if x.get('type') not in CASE_TYPES]
    out += [f'case {x["id"]}: check {x["check"]!r} is no checks/qualities/unchanged id' for x in c.get('cases') or [] if x.get('check') and x['check'] not in ids]
    out += [f'{k}: an entry without {SPEC_KEYS[k]}' for k in ('checks', 'qualities', 'unchanged', 'cases') for x in c.get(k) or [] if not x.get(SPEC_KEYS[k])]
    out += [f'check {x["id"]}: steps / expected name an API call or endpoint; a human check says what a person clicks or types and sees'
            ' (a backend change through the UI action that triggers it; no UI trigger: noUi, steps = the screen or log where its effect shows)'
            for x in c.get('checks') or []   # process.humanDocUiOnly false: a human check may name API calls
            if x.get('id') and cfg('process.humanDocUiOnly', True) is not False and API_WORDS.search(f'{x.get("steps", "")} {x.get("expected", "")}')]
    out += [f'{k} {x.get("id")}: spec {v!r} is no S-id (S<n> or <subject>:S<n>)' for k in ('checks', 'cases') for x in c.get(k) or []
            for v in _as_list(x.get('spec')) if not SID_REF.match(str(v))]
    out += [f'{k}: an object' for k in ('plan',) if c.get(k) and not isinstance(c[k], dict)]
    return out + ([] if c.get('title') else ['title'])


def cases_data(c, kind, tid=''):
    """formats/cases-<goals|ai|human>.json data from one cases spec (templates.md "Test cases")."""
    cases, head = c.get('cases') or [], f'{tid} {c.get("title", "")}'.strip()
    of = lambda cid: [x for x in cases if x.get('check') == cid]
    rnd = c.get('rounds') or []
    if kind == 'goals':
        row = lambda g, gid: {'id': gid, 'goal': (g.get('goal') or g.get('expected') or g.get('steps', '')) + _sids(g), 'how': g.get('how') or ' · '.join(
                              filter(None, [f'UI: {g["steps"]}' if g.get('steps') and g.get('expected') else '', ', '.join(x['id'] for x in of(g['id']))])),
                              'rule': g.get('rule') or g.get('expected', ''), 'result': _verdict([case_result(x) for x in of(g['id'])]) if of(g['id']) else ''}
        return {'head': head, 'change': str(c.get('change', '')), 'repos': _cell(c.get('repos', '')), 'env': str(c.get('env', 'none')), 'services': _cell(c.get('services', 'none')),
                'goals': [row(g, f'G{i} ({g["id"]})') for i, g in enumerate(c.get('checks') or [], 1)] + [row(g, g['id']) for k in ('qualities', 'unchanged') for g in c.get(k) or []],
                'plan': [f'{k}: {_cell(v)}' for k, v in (c.get('plan') or {}).items() if v], 'data': c.get('data') or '', 'repro': c.get('repro') or '',
                **({'strategy': plugin('docs').test_plan(tp, tp.get('strategy'))} if isinstance(tp := c.get('testPlan'), dict) else {}),   # 5b: the checks the strategy picks

                'rounds': [{'round': r.get('round'), 'bugs': r.get('bugs') or 'none', 'fix': r.get('fix') or ''} for r in rnd]}
    if kind == 'ai':
        return {'head': head, 'setup': c.get('setup') or '', 'matrix': _cell(c['matrix']) if c.get('matrix') else '',
                'cases': [{'id': f'{x["id"]} ({x["check"]})' if x.get('check') else x['id'], 'type': x.get('type'), 'steps': x.get('steps', ''), 'expected': x.get('expected', '') + _sids(x),
                           'result': case_result(x), 'evidence': _ev(x['id'], x.get('evidence'))} for x in cases],
                'rounds': [{k: r.get(k, '') for k in ('round', 'date', 'cases', 'result', 'bugs', 'fix', 'retest')} for r in rnd]}
    if kind != 'human':
        raise SystemExit(f'cases render: kind {kind!r}: goals | ai | human')
    areas, hh = {}, human_head()
    for t in c.get('checks') or []:   # a column by its name: '#', *step*, *expect*; the rest stay empty for the run
        st = (f'**No UI trigger** ({t["noUi"]}): ' if t.get('noUi') else '') + t.get('steps', '')
        areas.setdefault(t.get('area') or 'Checks', []).append([t['id'] if h == '#' else st if 'step' in h.lower() else t.get('expected', '') + _sids(t) if 'expect' in h.lower() else '' for h in hh])
    return {'title': str(c.get('title', '')), 'info': [{'k': k, 'v': v} for k, v in (('Tasks', c.get('tasks') or tid), ('Environment', c.get('environment') or ''), ('Logins', c.get('logins') or ''),
            ('Test data', c.get('testData') or ''))], 'changed': str(c.get('whatChanged') or c.get('change', '')),
            'switches': [{'setting': s.get('setting'), 'where': s.get('where', ''), 'value': s.get('value', '')} for s in c.get('switches') or []],
            'data': [f'{i}. {s}' for i, s in enumerate(_as_list(c.get('dataSteps')), 1)],
            'uiOnly': cfg('process.humanDocUiOnly', True) is not False, 'cols': list(hh), 'areas': [{'name': a, 'rows': r} for a, r in areas.items()],
            'oos': [{'item': o.get('item'), 'why': o.get('why', '')} for o in c.get('outOfScope') or []]}


def agent_arg(a):
    """cases ... -Agent <id> (any place): the caller's board join RUN-ID as CLAUDE_AGENT, as other kit verbs take it -> the rest of a."""
    i = next((n for n, x in enumerate(a) if x in ('-Agent', '--agent')), -1)
    if i < 0:
        return list(a)
    if i + 1 >= len(a) or a[i + 1].startswith('-'):
        raise SystemExit('cases ... -Agent <your board join RUN-ID>')
    os.environ['CLAUDE_AGENT'] = a[i + 1]
    return list(a[:i]) + list(a[i + 2:])


def cases_cmd(a):
    """cases add <task> <spec.json> [--replace] · result <task> <id> <PASS|FAIL|...> [<evidence> ...] · round <task> [--fix <sha>] [--bugs <t>]
    [--retest <t>] · render <task> goals|ai|human -> the rendered file's path · show <task>: cases, results, rounds, gaps · -Agent <RUN-ID>: your rows
    · clear <task> <case id|-> --field <f> [--undo]: drop a stale field (a waiver) from a case or (-) the task state
    · drop <task> <id> [<id> ...]: remove copied or stale rows (cases, checks) from the spec and its docs. Examples (one per verb):
      cases show T1
      cases clear T1 C1 --field waiver
      cases drop T1 K1 K2
      cases add T1 cases-t1.json
      cases result T1 A1 PASS A1_resp.json=https://drive.example/file/d/1Ab/view
      cases round T1 --fix 1a2b3c4 --bugs none
      cases render T1 ai"""
    verbs = ('add', 'result', 'round', 'render', 'show', 'clear', 'drop')
    if a and (a[0] == 'help' or any(x in ('--help', '-h') for x in a)):   # most usage errors were help asks (cases add --help became a task id): usage, exit 0
        print(cases_cmd.__doc__)
        return 0
    if len(a) >= 2 and a[0] not in verbs and a[1] in verbs:   # cases <task> <verb>: swapped
        a = [a[1], a[0]] + list(a[2:])
    if len(a) < 2 or a[0] not in verbs:
        near = difflib.get_close_matches(a[0].lower(), verbs, 1, 0.5) if a and a[0] not in verbs else []
        vb = a[0] if a and a[0] in verbs else near[0] if near else ''
        eg = next((x.strip() for x in cases_cmd.__doc__.splitlines() if x.strip().startswith(f'cases {vb} ')), '') if vb else ''   # the one matching example, not the whole usage (9x in learny-9)
        print((f'cases {vb} needs <task> first' if vb in a[:1] else f'cases {a[0] if a else ""}: no such verb, did you mean cases {vb}?' if vb else 'cases <verb> <task> ...: verbs ' + ', '.join(verbs))
              + (f'\n  e.g. {eg}' if eg else '') + '\n  (cases --help: every verb)', file=sys.stderr)
        return 2
    verb, tid, rest = a[0], a[1], a[2:]
    if verb == 'show':   # read-only: what an agent wanted from "cases show" (retro tidy-20261124-01)
        c =(state_read(task_file(tid)) or {}).get('cases')
        if not c:
            print(f'task {tid} has no cases spec: devtools.py cases add {tid} <spec.json> first')
            return 1
        print(f'cases {tid}: {c.get("title") or "(no title)"} · {len(c.get("rounds") or [])} round(s)')
        for k in c.get('cases') or []:
            print(f'  {k.get("id")} · {k.get("type") or "?"} · {k.get("result") or "open"}' + (f' (round {k["ran"]})' if k.get('ran') else ''))
        for r in c.get('rounds') or []:
            print(f'  round {r.get("round")}: {r.get("result") or "-"}' + (f' · failed {r["failed"]}' if r.get('failed') else ''))
        for g in cases_gaps(c):
            print(f'  GAP {g}')
        return 0
    if verb == 'render':
        print(cases_file(tid, rest[0] if rest else 'ai'))
        return 0
    if verb == 'clear':
        return cases_clear(tid, rest)
    if verb == 'drop':
        return cases_drop(tid, rest)
    opt = {rest[i][2:]: rest[i + 1] for i in range(len(rest) - 1) if rest[i] in ('--fix', '--bugs', '--retest')}
    if verb == 'add':
        if not (rest and os.path.isfile(rest[0])):
            raise SystemExit('cases add <task> <spec.json>: the second argument is a file path, never inline JSON (it loses its quotes on Windows): '
                             f'python -X utf8 crafty.py dir -Agent <id> -Item {tid} -Name cases.json, Write the spec there, then cases add {tid} <that path>')
        try:
            new = json.loads(open(rest[0], encoding='utf-8-sig').read())
        except ValueError as e:
            raise SystemExit(f'cases add: {rest[0]} is no JSON ({e})')
        if not isinstance(new, dict):
            raise SystemExit('cases add: the spec is one JSON object (templates.md "Test cases")')
    elif verb == 'result':
        if len(rest) < 2:
            raise SystemExit('cases result <task> <case id> <PASS|FAIL|NOT_TESTED_LOCAL ...> [<evidence link> ...]\n'
                             '  e.g. python -X utf8 devtools.py cases result T1 A1 PASS https://drive.example/a1.png')
        new = {'cases': [{'id': rest[0], 'result': rest[1], 'evidence': rest[2:]}]}   # evidence replaced: an old FAIL's link never stays
    gaps, mgap = [], ''

    def change(x):
        nonlocal gaps, mgap
        c = x.get('cases') or {}
        if verb == 'result' and rest[0] not in [k.get('id') for k in c.get('cases') or []]:
            ids = ', '.join(str(k.get('id')) for k in c.get('cases') or []) or 'none'
            raise SystemExit(f'cases result: {tid} has no case {rest[0]}; its cases: {ids} (a new one: cases add it first)')
        n = len(c.get('rounds') or []) + 1   # the round in progress
        if verb == 'result':
            new['cases'][0]['ran'] = n
        if verb == 'round':
            ran = [k for k in c.get('cases') or [] if k.get('result') and k.get('ran', n) == n]   # only cases run this round
            if not ran:   # no empty round
                raise SystemExit(f'cases round {tid}: no case result in round {n} (cases result first). Nothing was written.')
            cnt = {}
            for k in ran:
                w = str(k['result']).split()[0].upper()
                cnt[w] = cnt.get(w, 0) + 1
            c = merge_spec(c, {'rounds': [{'round': n, 'date': time.strftime('%Y-%m-%d'), 'cases': ', '.join(k['id'] for k in ran),
                                           'result': ', '.join(f'{v} {w}' for w, v in cnt.items()), 'bugs': opt.get('bugs') or 'none',
                                           'fix': opt.get('fix') or '', 'retest': opt.get('retest') or '',
                                           # a cause per round (retro tidy-20261124-03)
                                           'failed': '; '.join(f"{k['id']}: {k['result']}" for k in ran if str(k['result']).upper().startswith('FAIL'))}]})
        else:
            if verb == 'add':   # a shared task: never another agent's title or ids
                old_of = lambda k, i: next((x for x in c.get(k) or [] if isinstance(x, dict) and str(x.get('id')) == str(i)), None)
                dup = [f'{k} {e.get("id")}' for k in ('cases', 'checks', 'qualities', 'unchanged') for e in new.get(k) or [] if isinstance(e, dict) and not e.get('_del')   # a delete is no rewrite
                       and (o := old_of(k, e.get('id'))) and any(o.get(f) != v for f, v in e.items() if f != 'by')]
                if dup and '--replace' not in rest:   # never a silent overwrite
                    raise SystemExit(f'cases add: {", ".join(dup)} exist(s) with other values: a new id for a new case, or --replace to change it. Nothing was written.')
                own_spec(c, new, '--replace' in rest)
                if not c.get('checks') and not c.get('cases') and spec_wanted(tid)[0]:   # a goals doc born with a spec: its rule list is gated (spec_rule_gaps)
                    new['specRulesOn'] = True
            c = merge_spec(c, new)
        gaps = cases_gaps(c)
        if not gaps and verb in ('add', 'result'):   # the qa.matrix gap now, not at finish
            mgap = next((g for g in case_gaps(render_cases(c, 'ai', tid)) if g.startswith('UI cases miss qa.matrix')), '')
        x['cases'] = c
    task_index(tid, change)
    print(f'cases {tid}: {verb} ok' + (f' (render refuses until fixed: {"; ".join(gaps)})' if gaps else ''))
    if mgap:
        print(f'WARN cases {tid}: {mgap} (the spec\'s "matrix" field renders that line); doc and finish refuse until then', file=sys.stderr)
    if verb == 'add' and (sg := spec_trace_gaps(tid)):
        print(f'WARN cases {tid}: spec S-id(s) {", ".join(sg)} have no check or case citing them ("spec"); finish refuses until then', file=sys.stderr)
    return 0


def spec_cmd(a):
    """spec write <task|subject> <spec.json> [--subject] [--by <who>] · questions <key> · link <task> <subject> [--ids S1,S2]
    · trace <task> · show <task|subject> [--rules | --ids S1,S2 | --part <name> [--fields a,b] [--all]] · retire <task|subject> --reason <why> · template [feature|bug|subject] · setup
      spec write T1 spec-t1.json --by briefy-w2  (a task's spec: linked on T1 as its Spec line)
      spec questions T1 [--kind bug]  (open sections, parts, rule gaps: the interview; exit 1 when any)
      spec template bug  (the kind's sections; no kind: all three)
      spec setup  (once per machine: pinned mmdc into <runtime>/tools for diagram images)
      spec write orders-list spec.json --subject  (a standing spec for a module or flow)
      spec link T1 orders-list --ids S1,S3  (a task builds against a standing spec)
      spec trace T1  (S-ids no test case cites: exit 1; finish refuses them)
      spec retire T1 --reason 'superseded by T7'  (doc marked SUPERSEDED, Spec line and links removed)"""
    verbs = ('write', 'questions', 'link', 'trace', 'show', 'retire', 'template', 'setup')
    hlp = bool(a) and (a[0] in ('-h', '--help', 'help') or any(x in ('-h', '--help') for x in a))   # a verb's --help never runs it
    if hlp or not a or a[0] not in verbs or (len(a) < 2 and a[0] not in ('setup', 'template')):
        v = a[0] if a and a[0] in verbs else ''   # a verb's own lines (the whole usage + spec JSON fields was ~900 tokens per --help)
        own = [x.strip(' ·') for x in re.split(r'\n| · ', spec_cmd.__doc__) if v and re.match(rf'\s*(spec )?{v}\b', x)]
        print('\n'.join(own + ([SPEC_FIELDS] if v == 'write' else []) + ['all verbs: devtools.py spec --help']) if own else spec_cmd.__doc__ + '\n' + SPEC_FIELDS,
              file=sys.stdout if hlp else sys.stderr)
        return 0 if hlp else 2
    if a[0] == 'setup':
        print(mmdc_setup())
        return 0
    if a[0] == 'template':
        print(spec_template([k for k in a[1:2] if k in SPEC_KINDS] or SPEC_KINDS), end='')
        return 0
    opt = {a[i][2:]: a[i + 1] for i in range(len(a) - 1) if a[i] in ('--by', '--ids', '--reason', '--kind', '--part', '--fields')}
    verb, key = a[0], a[1]
    if verb == 'write':
        if len(a) < 3:
            raise SystemExit('spec write <task|subject> <spec.json> [--subject] [--by <who>]')
        print(spec_write(key, a[2], opt.get('by') or '', '--subject' in a))
    elif verb == 'questions':
        rec = spec_rec(key)
        qs = spec_questions(rec.get('data') or {'kind': opt.get('kind') or 'feature'})
        print('\n'.join(f'Q{i} {q}' for i, q in enumerate(qs, 1)) or f'{key}: ready (no open question)')
        return 1 if qs else 0
    elif verb == 'link':
        rec = _pub_read(f'{a[2]}:spec') if len(a) > 2 else {}
        if not rec.get('data'):
            raise SystemExit(f'spec link {key}: no spec {a[2] if len(a) > 2 else "<subject>"} (spec write <subject> <spec.json> --subject first)')
        ids = _as_list(opt.get('ids'))
        task_index(key, lambda x: x.update(specKey=a[2], **({'specIds': ids} if ids else {})))
        _pub_update(f'{a[2]}:spec', tasks=sorted(set(rec.get('tasks') or []) | {key}))
        link_task_spec(key, rec)
        print(f'spec {a[2]} v{rec.get("version")} linked on {key}' + (f' ({", ".join(ids)})' if ids else ''))
    elif verb == 'retire':
        print(spec_retire(key, opt.get('reason') or '', opt.get('by') or ''))
    elif verb == 'trace':
        gaps = spec_trace_gaps(key)
        print('\n'.join(f'{key}: {i} has no test case (cases add: a check or case with "spec": "{i}")' for i in gaps) or f'{key}: every S-id has a test case')
        return 1 if gaps else 0
    else:
        rec, rt = spec_rec(key), (state_read(task_file(key)) or {}).get('specRetest')
        if not rec.get('data'):
            print(f'{key}: no spec')
            return 1
        if '--rules' in a or opt.get('ids'):   # the reviewer's read: this task's rules (or --ids S1,S2) + its open decision ids + the spec's other S-ids
            rl, want = {str(r['id']): r for r in rec['data'].get('rules') or []}, _as_list(opt.get('ids')) or spec_wanted(key)[0]
            print('\n'.join(f'{i} {" ".join(str(rl[i].get("text") or "").split())} | {" ".join(str(rl[i].get("acceptance") or "").split())}' for i in want if i in rl))
            if opt.get('ids'):   # one rule's whole read: its edges and tests too
                print('\n'.join(f'  {k[:-1]} {i}: {json.dumps({x: y for x, y in e.items() if x != "rule"}, ensure_ascii=False)}' for k in ('edges', 'tests')
                                for e in rec['data'].get(k) or [] if isinstance(e, dict) for i in [str(e.get('rule'))] if i in want))
            print('\n'.join(f'OPEN {g.split()[1]}' for g in spec_decision_gaps(key)))
            if not opt.get('ids') and (rest_ids := [i for i in rl if i not in want and rl[i].get('status') != 'removed']):   # never a silent drop
                print(f'OTHER S-ids of the spec (a sibling task\'s, not this one\'s): {", ".join(rest_ids)}')
            return 0
        if opt.get('part'):   # one section, one line per entry, capped: never the whole JSON (a 14k-token spec Read 12-17, a 6.9k --part rules 12-21)
            v, cap, fs = rec['data'].get(opt['part']), 40, _as_list(opt.get('fields'))
            pick = lambda x: {k: y for k, y in x.items() if k in fs} if fs and isinstance(x, dict) else x   # --fields id,question: only those keys
            v = [pick(x) for x in v] if isinstance(v, list) and opt['part'] != 'rules' else pick(v)
            rows = ([f'{r.get("id")} {" ".join(str(r.get("text") or "").split())} | {" ".join(str(r.get("acceptance") or "").split())}' for r in v if isinstance(r, dict) and r.get('status') != 'removed']
                    if opt['part'] == 'rules' and isinstance(v, list) else [json.dumps(x, ensure_ascii=False) for x in v] if isinstance(v, list)
                    else [f'{k}: {y if isinstance(y, str) else json.dumps(y, ensure_ascii=False)}' for k, y in v.items()] if isinstance(v, dict)   # a key per line
                    else json.dumps(v, ensure_ascii=False, indent=1).splitlines())
            more = '' if '--all' in a or len(rows) <= cap else f'\n+{len(rows) - cap} more: --all' + (' (one rule whole: --ids S1)' if opt['part'] == 'rules' else '')
            print('\n'.join(rows if '--all' in a else rows[:cap]) + more)
            return 0
        print(f'{rec["key"]} v{rec.get("version")} {"retired: " + rec["retired"].get("reason", "") if rec.get("retired") else "ready" if rec.get("ready") else "draft"} {rec.get("url")} · S-ids '
              + ', '.join(str(r['id']) for r in rec['data'].get('rules') or [] if r.get('status') != 'removed')
              + (f' · retest {", ".join(rt["ids"])} (v{rt["version"]})' if rt else '')
              + f" · parts (--part <name> [--fields a,b]): {', '.join(k for k, v in rec['data'].items() if v and k != 'rules')}")
    return 0
def render_cmd(a):
    """render <kind> <spec.json> [<out file>]: the artefact's text on stdout or into the file (kinds: RENDERERS); refused on spec gaps."""
    if len(a) < 2 or a[0] not in RENDERERS:
        print(f'usage: devtools.py render {"|".join(RENDERERS)} <spec.json>', file=sys.stderr)
        return 2
    if a[0] == 'wave-brief' and len(a) < 3:
        print('usage: devtools.py render wave-brief <spec.json> <brief.md> (contracts + /buildy args land beside it)', file=sys.stderr)
        return 2
    con = {'contractsFile': os.path.basename(os.path.splitext(a[2])[0]) + '.contracts.md'} if a[0] == 'wave-brief' else None   # the file wave_files writes
    if a[0] == 'wave-brief' and (draft := [t for t in load_spec(a[1]).get('specs') or [] if not spec_rec(t).get('ready')]):   # Spec before build
        why = lambda t: f'retired: {r["retired"].get("reason")}' if (r := spec_rec(t)).get('retired') else 'not ready (devtools.py spec questions <task>)'
        raise SystemExit(f'wave-brief refused: spec of {"; ".join(f"{t} {why(t)}" for t in draft)}. Nothing was written.')
    if a[0] == 'wave-brief' and (gaps := globals().get('area_gaps', lambda s: [])(grouped(load_spec(a[1])))):   # adapters/precheck.py: area ids, the split
        raise SystemExit('wave-brief refused:\n' + '\n'.join(f'- {g}' for g in gaps) + '\nNothing was written.')
    txt = spec_text(a[1], a[0], add=con).rstrip('\n') + '\n'
    if len(a) > 2:   # an out file: written, its path printed
        try:
            extra = wave_files(load_spec(a[1]), a[2]) if a[0] == 'wave-brief' else {}
        except ValueError as e:   # wave_mode: a mode buildy.js refuses
            raise SystemExit(f'wave-brief refused: {e}. Nothing was written.') from None
        for path, body in {a[2]: keep_appended(a[2], txt) if a[0] == 'wave-brief' else txt, **extra}.items():
            with open(path, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(body)
            print(path)
        return 0
    sys.stdout.flush()
    sys.stdout.buffer.write(txt.encode('utf-8'))   # LF on every OS (a commit message, a golden file)
    return 0


def brief_cmd(a):
    """brief <wave-brief.md> <agent id>: one agent's part (a whole brief was ~6k tokens per devy, 12-17): the file's Sections map,
    every prose line, and of each table its header and the rows naming the agent, its items or its repos; a file with a '# ' section per
    agent: its own section and the shared ones, the others named by line range."""
    if len(a) < 2 or not os.path.isfile(a[0]):
        print('usage: devtools.py brief <wave-brief.md> <agent id>', file=sys.stderr)
        return 2
    lines = open(a[0], encoding='utf-8').read().splitlines()
    heads = [i for i, x in enumerate(lines) if x.startswith('## ')]
    cells = lambda x: [c.strip() for c in x.strip().strip('|').split('|')]
    at = next((i for i, x in enumerate(lines) if x.startswith('|') and cells(x)[0] == a[1]), -1)
    if at < 0:
        print(f'brief: no Agents row {a[1]} in {a[0]}', file=sys.stderr)
        return 1
    top = at
    while top > 0 and lines[top - 1].startswith('|'):
        top -= 1
    keys = {a[1]} | {w for h, c in zip(cells(lines[top]), cells(lines[at])) if h.lower() in ('items', 'repos') for w in re.findall(r'[\w.-]+', c)}
    hit = re.compile('|'.join(rf'(?<![\w-]){re.escape(k)}(?![\w-])' for k in sorted(keys)))
    h1 = [i for i, x in enumerate(lines) if x.startswith('# ')]
    segs = [(s, h1[k + 1] if k + 1 < len(h1) else len(lines)) for k, s in enumerate(h1)]
    own = [g for g in segs if any(lines[i].startswith('|') for i in range(*g))]   # a '# ' section per agent (bugbrief files): the others' text was ~2k tokens per agent
    skip = [g for g in own if not g[0] <= at < g[1]] if len(own) > 1 else []
    shown = lambda i: not any(s <= i < e for s, e in skip)
    cap = lambda s, e: min([e] + [b for b in h1 if s < b < e])   # a '## ' range ends at the next '# ' too
    print('Sections: ' + ' · '.join(f'L{s + 1}-{cap(s, heads[k + 1] if k + 1 < len(heads) else len(lines))} {lines[s][3:].split(" (")[0]}' for k, s in enumerate(heads) if shown(s)))
    if skip:
        print('Other agents\' sections (not yours): ' + ' · '.join(f'L{s + 1}-{e} {lines[s][2:60]}' for s, e in skip))
    n, end = 0, at
    while end + 1 < len(lines) and lines[end + 1].startswith('|'):
        end += 1
    for i, x in enumerate(lines):
        n = n + 1 if x.startswith('|') else 0
        if not shown(i):
            continue
        if n <= 2 or (i == at if top <= i <= end else hit.search(x)):   # the Agents table: its own row only (others share repos)
            print(x)
    return 0


# ---- plugins: adapters/*.py
def load_plugins(folder=os.path.join(KIT, 'adapters')):
    """adapters/*.py: register(dt) gets this module; others are scripts."""
    if (this := sys.modules.get(__name__)) is None:  # spec-loaded
        this = type('M', (), {})(); this.__dict__ = globals()
    for path in sorted(glob.glob(os.path.join(folder, '*.py'))):
        spec = importlib.util.spec_from_file_location('kit_plugin_' + os.path.splitext(os.path.basename(path))[0], path)
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)
        getattr(plugin, 'register', lambda dt: None)(this)


load_plugins()


# ---- selftest: offline checks
def selftest():
    """Offline checks (missing body file refused; mergeAfter finds producers, warns on an unmatched repo name; merge_word).
    Exit 0 = all pass."""
    import contextlib as _c, io
    fails = 0
    CFG.pop('holdMerge', None); CFG.pop('steps', None)
    from _kit.config import effective as _eff   # process_gates reads the cached effective config: same object, cleaned in place
    for lay in (CFG, _eff()):
        lay.pop('process', None); lay.pop('naming', None)
        if isinstance(lay.get('docs'), dict): lay['docs'] = {k: v for k, v in lay['docs'].items() if k != 'testingDocs'}
    globals().update(TRACKER_TYPE='none', TAG='')   # a person's tracker.type never steers the selftest (cases set their own)
    os.environ['KIT_ORG_DIR'] = os.path.join(KIT_DIR, '.runtime', 'selftest-no-org')   # nor an org lock (_kit.steps reads it for a passed config)
    import kitbag as _kb   # the person's org / personal layers never steer the selftest's gates (a personal LOOP off failed 4 cases; docs.testingDocs / process 24)
    globals()['step'] = lambda k, conf=None, kind=None, repos=(), run=None: _kb.step_resolve(
        k, _kb.steps_registry(), CFG if conf is None else conf, {'kind': kind, 'repos': list(repos or []), 'run': run})['value']

    def expect(what, cond):
        nonlocal fails
        print(('PASS ' if cond else 'FAIL ') + what)
        fails += 0 if cond else 1

    def refused(what, fn, text):
        try:
            fn(); expect(what, False)
        except SystemExit as e:
            expect(what, text in str(e))
    g0 = globals()   # the legacy steps.policy.gates / mr.footer rows; neutral checks below
    LEGACY_GATES = {'promote': 'builtin:testingDocs', 'merge': 'builtin:testingDocs', 'finish': 'builtin:testingDocs', 'mrBody': 'builtin:testingDocs', 'bugFix': 'builtin:reproRow'}
    CFG['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}; g0['FOOTER'] = '\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)'
    refused('a missing body file is refused', lambda: _body('no-such-body.md'), 'file not found')
    expect('multi-line body text passes', _body('a\nb') == 'a\nb')
    refused('merge: a repo name instead of a worktree folder is refused', lambda: remote('no-such-checkout-x1'), 'not a folder')
    page = md_to_html('![shot 1](https://x/a.png "260") [link](https://y)\n![b](c.png)')
    expect('md_to_html: images with width (default 600) and captions, links stay links', '<img src="https://x/a.png" width="260"><br><i>shot 1</i>' in page
           and '<img src="c.png" width="600">' in page and '<a href="https://y" target="_blank" rel="noopener">link</a>' in page)
    spec_only = ['svc/api/cypress/**', 'svc/api/package.json']   # incident 2026-11-14: a spec-only area's MR changed product files
    diff = ['svc/api/cypress/e2e/inv.cy.js', 'svc/api/package.json', 'svc/api/src/main/java/InventoryService.java', 'svc/api/cypress.config.js']
    expect('scope: files outside the area globs are named (** any depth, an exact file, a sibling is outside)',
           scope_outside(diff, spec_only) == diff[2:] and scope_outside(diff, []) == [] and scope_outside(['a/b/c.ts'], ['a/']) == []
           and scope_outside(['a/x.ts', 'a/b/x.ts'], ['a/*.ts']) == ['a/b/x.ts'] and scope_outside(['x/test/y.ts', 'test/z.ts'], ['**/test/**']) == []
           and scope_outside(['s/a.ts', 's/b/c.html', 's/d.css', 'S/a.ts'], ['s/**/*.{ts,html}']) == ['s/d.css', 'S/a.ts'])   # {a,b}, case kept
    expect('scope: {a, b} with a space matches; merge --scope widens the STEP\'s area, never narrows it',
           scope_outside(['p/b/x', 'p/c/x'], ['p/{a, b}/*']) == ['p/c/x'] and merge_scope('ai/**', ['db/**', 'ai/**']) == ['ai/**', 'db/**']
           and merge_scope('', ['db/**']) == ['db/**'])
    no = scope_refusal(diff, spec_only, 'f/t1-specs', what='merge')
    expect('scope: the refusal names the files, the area and the decision path', 'merge refused: 2 file(s)' in no and 'InventoryService.java' in no
           and '-Gate scope -Item f/t1-specs' in no and scope_refusal(diff[:2], spec_only, 'b') == '')
    td = tempfile.mkdtemp(); lg = os.path.join(td, 'scopes.jsonl')
    with open(lg, 'w', encoding='utf-8') as fh:
        fh.write(''.join(json.dumps({'event': 'area', 'mr': 'api!5', 'globs': g}) + '\n' for g in (['old/**'], spec_only)) + '{"event": "area", "mr": "api!55", "globs": ["x"]}\n{"event": "area", "mr": "api!5", "glo\n')
    expect('scope: a deferred merge (no record, no --scope) takes the MR\'s last logged area, a torn line skipped', scope_of(td, '', 'api!5', lg) == spec_only
           and scope_of(td, '', 'api!6', lg) == [] and scope_of(td, 'a/**, b/', 'api!5', lg) == ['a/**', 'b/'])
    for c in (['init', '-q', '-b', 'f/area-m'], ['-c', 'user.name=t', '-c', 'user.email=t@e', 'commit', '-q', '--allow-empty', '-m', 'x']):
        subprocess.run(['git', '-C', td, *c], capture_output=True)
    with open(os.path.join(td, '.git', 'claude-scope'), 'w', encoding='utf-8') as fh:
        fh.write('web/site/**\n')   # incident 2026-11-21: a re-leased slot refused another branch's MR
    expect('scope: merge reads the worktree record only when the slot is on the MR\'s branch, else the MR\'s logged area',
           scope_of(td, '', 'api!5', lg, branch='f/area-m') == ['web/site/**'] and scope_of(td, '', 'api!5', lg, branch='fix/other') == spec_only
           and scope_of(td, '', 'api!6', lg, branch='fix/other') == [])
    shutil.rmtree(td, ignore_errors=True)
    wb = {'name': 'w', 'today': 'specs live in specs/', 'mandate': ['m'], 'agents': [{'id': 'W2c', 'items': 'A1', 'area': 'specs', 'paths': spec_only}]}
    expect('wave brief: an area\'s paths are in the brief and the /buildy args', 'svc/api/cypress/**' in render_wave_brief(wb)
           and json.loads(wave_files(wb, 'b.md')['b.args.json'])['agents'][0]['paths'] == spec_only)
    wm = {**wb, 'agents': [{**wb['agents'][0], 'migrationRange': '20261203640000-099'}]}
    expect('wave brief: an area\'s migrationRange reaches the /buildy args as migrations (datay review)',
           json.loads(wave_files(wm, 'b.md')['b.args.json'])['agents'][0].get('migrations') == '20261203640000-099' and 'migrationRange' not in json.loads(wave_files(wm, 'b.md')['b.args.json'])['agents'][0])
    w2 = {**wb, 'agents': [{**wb['agents'][0], 'id': 'a1', 'startAfter': 'migration 0640 merged'}, {**wb['agents'][0], 'id': 'a2', 'startAfter': ['a1']}]}
    sa_ags = json.loads(wave_files(w2, 'b.md')['b.args.json'])['agents']
    expect('wave brief: startAfter (no buildy key) -> dependsOn for an area id, else the note; never a refused args key',
           sa_ags[1].get('dependsOn') == ['a1'] and 'start after: migration 0640 merged' in sa_ags[0].get('note', '') and not any('startAfter' in a for a in sa_ags))
    bad_mode = ''
    try:
        wave_mode('hotfix')
    except ValueError as x:
        bad_mode = str(x)
    expect('wave brief: mode fix -> bugfix, build -> feature, none -> feature, an unknown one refused',
           json.loads(wave_files({**wb, 'mode': 'fix'}, 'b.md')['b.args.json'])['mode'] == 'bugfix' and wave_mode('build') == 'feature'
           and wave_mode(None) == 'feature' and 'not a /buildy mode' in bad_mode)
    expect('wave brief: the MR title and body limits from "Writing standards" (retro 2026-11-22)', ' '.join(f'; {prose_limits("mr-body") or "mr-body"}'.split()) in ' '.join(render_wave_brief(wb).split())
           and (not os.path.exists(os.path.join(KIT_DIR, 'skills/crafty/references/templates.md')) or ' limits ' in prose_limits('mr-body')))   # a test kit may lack templates.md
    td = tempfile.mkdtemp(); wsp, wbp = os.path.join(td, 'w.json'), os.path.join(td, 'wave-x.md')
    with open(wsp, 'w', encoding='utf-8') as fh:
        json.dump(wb, fh)
    with contextlib.redirect_stdout(io.StringIO()):
        render_cmd(['wave-brief', wsp, wbp])
    expect('wave brief: names the contracts file it writes (<brief stem>.contracts.md)', '`wave-x.contracts.md`' in open(wbp, encoding='utf-8').read() and os.path.isfile(os.path.join(td, 'wave-x.contracts.md')))
    with open(wbp, encoding='utf-8') as fh:
        wb_txt = re.sub(r'(?m)^(#+ Findings \(rechy\)[^\n]*\n)', r'\1- F1 spike says yes\n', fh.read(), count=1)
    with open(wbp, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(wb_txt)
    with contextlib.redirect_stdout(io.StringIO()):
        render_cmd(['wave-brief', wsp, wbp])
    expect('wave brief: a re-render keeps the Findings (rechy) section; args.brief is absolute (tidy-27)', '- F1 spike says yes' in open(wbp, encoding='utf-8').read()
           and os.path.isabs(json.loads(wave_files(wb, 'b.md')['b.args.json'])['brief']))
    shutil.rmtree(td, ignore_errors=True)
    # order (owner 2026-11-23): dependsOn + producers -> waves
    wo = {'name': 'v2', 'agents': [{'id': 'A', 'task': 't1'}, {'id': 'B', 'task': 't2', 'dependsOn': ['A']}, {'id': 'C', 'task': 't3'}, {'id': 'D', 'task': 't4'}, {'id': 'E', 'task': 't4'}],
          'contracts': [{'producer': 'B', 'consumers': 'C, D'}]}
    ot = order_tasks(wo); cy = wave_order({'agents': [{'id': 'X', 'dependsOn': ['Y']}, {'id': 'Y', 'dependsOn': ['X']}, {'id': 'Z'}]})[0]
    expect('wave order: A, B (dependsOn), C (consumer); D / E share t4 (skipped); labels "<name> wave <n>" (naming: wave-<n>); a cycle: own row',
           wave_order(wo)[0] == [(1, ['A', 'E']), (2, ['B']), (3, ['C', 'D'])] and [(t['task'], t['wave'], t['waitsOn']) for t in ot['tasks']] == [('t1', 'v2 wave 1', []), ('t2', 'v2 wave 2', ['t1']), ('t3', 'v2 wave 3', ['t2'])]
           and cy == [(1, ['Z']), ('cycle', ['X', 'Y'])] and '| 2 | B | t2 | A |' in render_wave_brief(wo) and 'b.order.json' in wave_files({**wo, 'mandate': ['m']}, 'b.md'))
    agent_env = {n: os.environ.pop(n, None) for n in ('CLAUDE_AGENT', 'KIT_AGENT')}
    try:
        own_spec({'by': 'AA', 'checks': [{'id': 'S2', 'by': 'BB'}]}, {'checks': [{'id': 'S3'}]})
        anon = ''
    except SystemExit as e:
        anon = str(e)
    finally:
        os.environ.update({n: v for n, v in agent_env.items() if v})
    expect('cases add: no CLAUDE_AGENT on a spec holding agents\' rows is refused', 'holds rows of AA, BB: set CLAUDE_AGENT' in anon)
    oa_real, agent_env = globals()['owner_active'], {n: os.environ.get(n) for n in ('CLAUDE_AGENT', 'KIT_AGENT')}
    globals()['owner_active'], os.environ['CLAUDE_AGENT'] = (lambda a: a == 'BB'), 'CC'
    own_old = {'by': 'AA', 'title': 'AA title', 'checks': [{'id': 'S2', 'by': 'BB'}, {'id': 'S4', 'by': 'DD'}]}
    def own_try(new, rep):
        try:
            with _c.redirect_stderr(io.StringIO()):
                own_spec(own_old, new, rep)
            return new
        except SystemExit as e:
            return str(e)
    try:
        own_gone, own_plain, own_live = own_try({'checks': [{'id': 'S4'}], 'title': 'CC title'}, True), own_try({'checks': [{'id': 'S4'}]}, False), own_try({'checks': [{'id': 'S2'}]}, True)
    finally:
        globals()['owner_active'] = oa_real
        for n, v in agent_env.items():
            os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
    expect('cases add --replace: a row of an agent that left the board is taken over (by = caller), the first adder\'s title kept; without --replace, or a live owner\'s row, refused',
           isinstance(own_gone, dict) and own_gone['checks'][0]['by'] == 'CC' and 'title' not in own_gone and 'S4 (DD)' in str(own_plain) and 'S2 (BB)' in str(own_live))
    fc = {'checks': [{'id': 'T1'}], 'qualities': [{'id': 'Q1'}], 'cases': [{'id': 'A1', 'check': 'T1', 'result': 'NOT_TESTED_LOCAL'}, {'id': 'A2', 'steps': 'open Help', 'expected': 'Help shows', 'result': 'NOT_TESTED_LOCAL: stub'},
                                              {'id': 'A3', 'result': 'PASS'}, {'id': 'A4', 'check': 'Q1', 'result': 'NOT_TESTED_LOCAL'}, {'id': 'A5', 'steps': 'POST /api/x', 'result': 'NOT_TESTED_LOCAL'}]}
    expect('finish: an uncarried NOT_TESTED_LOCAL case gets a human check (free T id, its steps, API case noUi); carried or PASS: none',
           cases_fill_checks(fc) == ['A2 -> T3', 'A5 -> T4'] and fc['cases'][1]['check'] == 'T3' and fc['checks'][1]['steps'] == 'open Help' and fc['checks'][2].get('noUi')
           and not [g for g in cases_gaps(fc) if g.startswith('check ')] and not cases_fill_checks(fc))
    ng, nv = globals(), {}
    nd = tempfile.mkdtemp()
    nf = os.path.join(nd, 'T9-ai.md')
    open(nf, 'w', encoding='utf-8').write('new round')
    for n_, f_ in (('state_read', lambda f: {'cases': {'checks': [1]}}), ('task_file', lambda k: os.path.join(nd, 'none.json')), ('cases_file', lambda t, k: nf),
                   ('docs', lambda: [{'key': 'testing-ai'}]), ('kit_path', lambda n, **k: nd),
                   ('_pub_read', lambda k: {'url': 'https://d/1', 'rounds': [{'body': 'old round', 'seq': 1, 'src': os.path.normcase(os.path.abspath(nf))}]})):
        nv[n_], ng[n_] = ng.get(n_), f_
    try:
        newest = (_newest_doc('T9', 'testing-ai', 'ai', 'https://d/1'), _newest_doc('T9', 'testing-ai', 'ai', 'https://d/other'), _newest_doc('T9', 'testing-ai', 'ai', None))
        ng['_pub_read'] = lambda k: {'url': 'https://d/1', 'rounds': [{'body': 'hand written', 'seq': 1, 'src': 'x.md'}]}
        hand = _newest_doc('T9', 'testing-ai', 'ai', 'https://d/1')
    finally:
        ng.update(nv); shutil.rmtree(nd, ignore_errors=True)
    expect('finish: the task\'s own published doc by URL while its cases spec renders another text -> the rendered file (newest round); another URL, none or a hand-written round: as given',
           newest == (nf, 'https://d/other', None) and hand == 'https://d/1')
    with _c.redirect_stdout(io.StringIO()) as hp:
        hrc = spec_cmd(['write', 'T1', 'nofile.json', '--help'])   # usage, exit 0, nothing published
    expect('spec write ... --help: usage and exit 0 before anything is written', hrc == 0 and 'spec write' in hp.getvalue())
    with _c.redirect_stdout(io.StringIO()) as hp2:
        hrc2 = spec_cmd(['setup', '--help'])   # usage too: mmdc is not installed
    expect('spec setup --help: that verb\'s usage and exit 0, no install', hrc2 == 0 and 'spec setup' in hp2.getvalue() and 'spec write' not in hp2.getvalue())
    sg, sv = globals(), {}
    for n_, f_ in (('spec_rec', lambda k: {'data': {'rules': [{'id': 'S1', 'text': 'one'}, {'id': 'S2', 'text': 'two'}, {'id': 'S3', 'status': 'removed'}]}}),
                   ('spec_wanted', lambda k: (['S1'] if k == 'T1' else ['S2'], {})), ('spec_decision_gaps', lambda k: []), ('state_read', lambda f: {}), ('task_file', lambda k: k)):
        sv[n_], sg[n_] = sg.get(n_), f_
    try:
        with _c.redirect_stdout(io.StringIO()) as rp:
            spec_cmd(['show', 'T1', '--rules'])
        with _c.redirect_stdout(io.StringIO()) as rp_id:
            spec_cmd(['show', 'T1', '--ids', 'S2'])
    finally:
        sg.update(sv)
    expect('spec show --rules: this task\'s rules, the spec\'s other S-ids on the OTHER line, never a removed rule; --ids: those rules only',
           'S1 one' in rp.getvalue() and 'OTHER S-ids' in rp.getvalue() and rp.getvalue().rstrip().endswith('S2') and 'S3' not in rp.getvalue()
           and rp_id.getvalue().strip() == 'S2 two |')
    bd = tempfile.mkdtemp(); bf = os.path.join(bd, 'b.md')
    open(bf, 'w', encoding='utf-8').write('# W\n## Repos\n| Repo | X |\n|---|---|\n| r1 | a |\n| r2 | b |\n## Agents\n| Agent | Items | Repos |\n|---|---|---|\n'
                                          '| A | T1 | r1 |\n| B | T2 | r1 |\n## Rule changes\n- T2 only\n')
    with _c.redirect_stdout(io.StringIO()) as bp:
        brief_cmd([bf, 'A'])
    open(bf, 'w', encoding='utf-8').write('# Wave\nshared line\n# Brief A\n## Ownership\n| Agent | Items |\n|---|---|\n| A | T1 |\nA prose\n'
                                          '# Brief B\n## Ownership\n| Agent | Items |\n|---|---|\n| B | T2 |\nB prose\n')
    with _c.redirect_stdout(io.StringIO()) as bp2:
        brief_cmd([bf, 'A'])
    shutil.rmtree(bd, ignore_errors=True)
    expect('brief <file> <agent>: the Sections map, its own Agents row, the Repos rows it names, every prose line',
           bp.getvalue().startswith('Sections: L2-6 Repos · L7-11 Agents') and '| A | T1 |' in bp.getvalue() and '| B |' not in bp.getvalue()
           and '| r1 |' in bp.getvalue() and '| r2 |' not in bp.getvalue() and '- T2 only' in bp.getvalue())
    expect('brief: a "# " section per agent -> its own and the shared text, the others named by range, never printed',
           'shared line' in bp2.getvalue() and 'A prose' in bp2.getvalue() and 'B prose' not in bp2.getvalue() and 'L9-15 Brief B' in bp2.getvalue())
    expect('mr-title refusal: a filled example of the format', _title_example() and '{' not in _title_example())

    fd, path = tempfile.mkstemp(suffix='.json')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'tasks': {'T1': {'mergeAfter': ['web!5>api!3', 'other!5>api!4']}}}, f)
    err = io.StringIO()
    with _c.redirect_stderr(err):
        out = unmerged_producers('group/web', '5', lambda r, i: 'opened', tracking=path)
    os.remove(path)
    expect('the open producer is found', out == [('api!3', 'opened', 'T1')])
    expect('a pair naming another repo is reported', 'names repo other' in err.getvalue())
    expect('merge_word reads the last line', merge_word('x\nWAIT') == 'WAIT' and merge_word('x') == 'NOT_MERGED')
    # merge gate over the adapter verbs (_host faked)
    g = globals()
    saved = {k: g[k] for k in ('_host', 'remote', 'unmerged_producers', '_progress', 'kit_path', 'merge_loop_gap') if k in g}
    old = '2020-01-01T00:00:00Z'
    calls = []

    def fake(runs=(), cfg=True, hp=None, put=None):
        st = {'merged': False}

        def h(verb, **a):
            calls.append((verb, a))
            if verb == 'mr.merge':
                st['merged'] = put is None and not a.get('auto')
                return put or {}
            if verb == 'mr.get':
                return {'state': 'merged'} if st['merged'] else {'state': 'opened', 'sha': 'abc', 'source_branch': 'f/x', 'target_branch': 'main', 'updated_at': old, 'head_pipeline': hp}
            return {'ci.runs': list(runs) if isinstance(runs, tuple) else runs, 'ci.config': cfg}.get(verb, {})
        return h
    merged = lambda: [a for v, a in calls if v == 'mr.merge']
    sleep0, time.sleep = time.sleep, lambda s: None   # fake clock: re-read waits cost nothing
    mt = tempfile.mkdtemp()
    try:
        g['remote'] = lambda wt: ('gitlab', 'g/r'); g['unmerged_producers'] = lambda *a, **k: []; g['_progress'] = lambda m: None
        g['kit_path'] = lambda n, **k: os.path.join(tempfile.mkdtemp(dir=mt), 'tracking.json')   # a fresh tracking file per call
        g['merge_loop_gap'], g['_host'] = lambda *a: '', fake()
        expect('CI, no head pipeline after 5 min: NOT_MERGED, no merge', merge_word(auto_merge('.', '7', max_wait=0)) == 'NOT_MERGED' and not merged())
        calls.clear(); g['_host'] = fake(runs={'raw': 'error: 500'})
        expect('a failed pipeline query is WAIT, no merge call', merge_word(auto_merge('.', '7', max_wait=0)) == 'WAIT' and not merged())
        calls.clear(); g['_host'] = lambda verb, **a: calls.append((verb, a)) or {'raw': 'null'}
        res = auto_merge('.', '7', max_wait=0)
        expect('no MR state: mr.get retried once, WAIT names the project and the reply', merge_word(res) == 'WAIT' and 'g/r' in res
               and "'raw': 'null'" in res and [v for v, _ in calls] == ['mr.get', 'mr.get'])
        def nd(body):   # a fake per case: merged state carries from mr.merge to the re-read
            f = fake(cfg=False)
            return lambda v, **a: dict(f(v, **a), description=body) if v == 'mr.get' else f(v, **a)
        ok = [merge_word(auto_merge('.', '7')) for g['_host'] in (nd('Testing doc:\n\nNone of the old steps'), nd('- Testing doc: none yet, link below'))]
        calls.clear(); g['_host'] = nd('Fix x\n- Testing doc: none · Sibling MRs: -')
        r = auto_merge('.', '7'); none_merged = not merged()
        calls.clear(); g['_host'] = nd('- Testing doc: https://doc/1 (none of the old steps)')
        expect('MR body "Testing doc: none": NOT_MERGED, no merge call; a linked doc merges', merge_word(r) == 'NOT_MERGED' and 'Testing doc: none' in r
               and none_merged and merge_word(auto_merge('.', '7')) == 'MERGED' and ok == ['MERGED', 'MERGED'])
        tt0 = g['TRACKER_TYPE']; g['TRACKER_TYPE'] = 'clickup'
        calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: pending'); rp = auto_merge('.', '7'); pend = not merged()
        g['OVERRIDE'] = 'owner: waive the local loop'; calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: pending')
        ro = merge_word(auto_merge('.', '7')); g['OVERRIDE'] = ''
        expect('merge --override (a loop / repro waiver) still needs the task\'s testing docs: NOT_MERGED', ro == 'NOT_MERGED' and not merged())
        calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: [d](https://doc/1)\n- Testing doc (AI): https://doc/2'); g['TRACKER_TYPE'] = tt0
        expect('MR with a task link: "Testing doc: pending" NOT_MERGED, a linked doc merges', merge_word(rp) == 'NOT_MERGED' and pend and merge_word(auto_merge('.', '7')) == 'MERGED')
        kl0, logged = g['kitlog'], []; g['kitlog'] = lambda *a: logged.append(a); g['TRACKER_TYPE'] = 'clickup'; g['NO_DOCS'] = 'foundation area M'
        try:
            calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: none'); rx = merge_word(auto_merge('.', '7'))
        finally:
            g['kitlog'], g['NO_DOCS'], g['TRACKER_TYPE'] = kl0, '', tt0
        expect('merge --no-docs: a foundation area\'s task MR with no / "none" doc lines merges, the exemption logged with its reason',
               rx == 'MERGED' and [x[1] for x in logged if x[1] == 'docs-exempt'] and any(x[2].get('reason') == 'foundation area M' for x in logged if x[1] == 'docs-exempt'))
        pr0, tag0 = g['_pub_read'], g['TAG']; g['TAG'] = 'CU-'; g['TRACKER_TYPE'] = 'clickup'
        g['_pub_read'] = lambda key: {'url': f'https://d/{key.split(":")[1]}'} if key.startswith('T7:') and not key.endswith(g.get('_nodoc', '-')) else {}
        tb = lambda body: (lambda f: lambda v, **a: dict(f(v, **a), source_branch='f/CU-T7-x') if v == 'mr.get' else f(v, **a))(nd(body))
        lb = 'https://app.clickup.com/t/T7\n## Links\n- Testing doc: pending\n\n' + FOOTER
        calls.clear(); g['_host'] = tb(lb); rf = merge_word(auto_merge('.', '7')); up = [a.get('body', '') for v, a in calls if v == 'mr.update']
        g['kitlog'], g['NO_DOCS'] = (lambda *a: None), 'foundation area M'
        calls.clear(); g['_host'] = tb(lb); rnd = merge_word(auto_merge('.', '7')); upn = [a.get('body', '') for v, a in calls if v == 'mr.update']
        g['kitlog'], g['NO_DOCS'] = kl0, ''
        expect('merge --no-docs never drops a task\'s published docs: it merges and still writes their lines (a waiver changes when, not what)',
               rnd == 'MERGED' and any('https://d/testing-doc' in b for b in upn))
        g['_host'] = tb(lb.replace('pending', 'none')); rnone = merge_word(auto_merge('.', '7')); rt0, ups = g['read_tracking'], []
        g['read_tracking'] = lambda *a: {'tasks': {'T7': {'mrs': ['o/web!5', 'web!6']}}}
        g['_host'] = lambda v, **a: (ups.append(a) or {}) if v == 'mr.update' else ({'state': 'opened', 'title': 't', 'description': 'x'} if a.get('repo') == 'o/web' else {})
        cfg0 = g['CFG']; g['CFG'] = {}   # hermetic: a live repos[] entry 'web' would rewrite o/web!5
        with _c.redirect_stderr(io.StringIO()):
            rr = refresh_mr_docs('T7', 'github', states=(rst := []))
        g['read_tracking'], g['CFG'] = rt0, cfg0; rfin = rr == ['o/web!5'] and rst == [('o/web!5', 'opened', True), ('web!6', 'unreadable', False)] and 'Testing doc (AI): https://d/testing-ai' in ups[0]['body'] and rnone == 'MERGED'
        g['_nodoc'] = 'testing-ai'; calls.clear(); g['_host'] = tb(lb); rn = auto_merge('.', '7'); nm = not merged()
        wl, miss = with_doc_lines(lb, 'T7'); wm = with_doc_lines(lb.replace('- Testing doc: pending', '- Testing doc: https://d/T8-doc\n- Testing doc: pending'), 'T7')[0]; g.pop('_nodoc')
        g['_pub_read'] = lambda key: {'rounds': [{'body': g['_aib']}]} if key == 'T7:testing-ai' else {}
        fb = lambda: (lambda f: lambda v, **a: dict(f(v, **a), source_branch='fix/CU-T7-x') if v == 'mr.get' else f(v, **a))(nd('x'))
        lw0, g['_loop_waived'] = g['_loop_waived'], lambda tid: False   # hermetic: no decide check child
        g['_aib'] = '| A1 | regression | s | ok | PASS | [j](https://j) |'; calls.clear(); g['_host'] = fb(); rb = auto_merge('.', '7'); bnm = not merged()
        g['_aib'] += '\n| A0 | repro | the bug, then the fix | 500, then 200 | PASS | [j](https://j) |'; calls.clear(); g['_host'] = fb()
        expect('merge: a bug fix (branch fix/) whose AI doc has no repro row: NOT_MERGED, no merge call; with one: MERGED',
               merge_word(rb) == 'NOT_MERGED' and 'no local reproduction' in rb and bnm and merge_word(auto_merge('.', '7')) == 'MERGED')
        g['_loop_waived'] = lw0
        g['_pub_read'], g['TAG'], g['TRACKER_TYPE'] = pr0, tag0, tt0
        expect(f'merge: a task MR without doc lines (or "none") gets them from the published docs and merges; finish writes them into tracked open MRs; a doc not published: NOT_MERGED naming it ({rf}, {miss})',
               rf == 'MERGED' and rfin and up and '## Links\n- Testing doc: https://d/testing-doc\n- Testing doc (AI): https://d/testing-ai\n' in up[0] and 'pending' not in up[0]
               and merge_word(rn) == 'NOT_MERGED' and 'testing-ai' in rn and nm and miss == ['testing-ai'] and 'Testing doc: https://d/testing-doc' in wl and 'pending' not in wl and '- Testing doc: https://d/T8-doc' in wm and 'pending' not in wm)   # several tasks: lines merged
        # neutral: no steps.policy.gates -> no doc lines or refusals
        g['CFG']['steps'] = {}; g['TRACKER_TYPE'] = 'clickup'; g['TAG'] = 'CU-'
        g['_pub_read'] = lambda key: {}
        calls.clear(); g['_host'] = tb('https://app.clickup.com/t/T7\n- Testing doc: none'); n1 = merge_word(auto_merge('.', '7')); n1u = [v for v, _ in calls if v == 'mr.update']
        calls.clear(); g['_host'] = fb(); n2 = merge_word(auto_merge('.', '7'))
        hk = os.path.join(tempfile.mkdtemp(), 'gate.py')
        with open(hk, 'w', encoding='utf-8') as fh:
            fh.write('import json, sys\np = json.load(sys.stdin)\nprint(p["gate"] + " says no to " + p["mr"])\nsys.exit(0 if p["branch"].startswith("ok/") else 1)\n')
        g['CFG']['steps'] = {'policy': {'gates': {'merge': f'"{sys.executable}" "{hk}"'}}}
        calls.clear(); g['_host'] = tb('x'); n3 = auto_merge('.', '7'); n3m = not merged()
        hok = process_gate('merge', {'mr': 'g/r!7', 'branch': 'ok/x'})
        shutil.rmtree(os.path.dirname(hk), ignore_errors=True)
        g['CFG']['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}
        g['_pub_read'], g['TAG'], g['TRACKER_TYPE'] = pr0, tag0, tt0
        expect(f'steps.policy.gates unset: a task MR with no / "none" doc lines and a bug fix with no repro row merge, no body rewrite; a hook gate refuses with its stdout, exit 0 passes ({n1}, {n2}, {n3!r})',
               n1 == 'MERGED' and not n1u and n2 == 'MERGED' and merge_word(n3) == 'NOT_MERGED' and 'merge says no to g/r!7' in n3 and n3m and hok[0] and hok[2].endswith(f'"{hk}"'))
        calls.clear(); g['_host'] = fake(cfg=False)
        expect('no CI config: merged at once, not merge-when-green', merge_word(auto_merge('.', '7')) == 'MERGED' and merged() and not merged()[0]['auto'])
        repos0 = CFG.get('repos'); CFG['repos'] = [{'name': 'r', 'ci': {'mrPipelines': False}}]
        try:
            calls.clear(); g['_host'] = fake()
            expect('repos[].ci.mrPipelines false: no pipeline wait, merged at once', merge_word(auto_merge('.', '7', max_wait=0)) == 'MERGED'
                   and merged() and not merged()[0]['auto'] and not [v for v, _ in calls if v.startswith('ci.')])
        finally:
            CFG.pop('repos') if repos0 is None else CFG.update(repos=repos0)
        calls.clear(); g['_host'] = fake(hp={'status': 'running'}, put={'state': 'opened'})
        expect('running checks, nothing scheduled: WAIT', merge_word(auto_merge('.', '7')) == 'WAIT' and merged()[0]['auto'])
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'ci_quota_exceeded'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        r = auto_merge('.', '7')
        expect('infra-only job failures: INFRA retry, no merge', r.startswith('INFRA ci_quota_exceeded') and merge_word(r) == 'PIPELINE_FAILED' and not merged())
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'script_failure'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        expect('a script failure: fix it', 'fix it' in auto_merge('.', '7'))
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'stuck_or_timeout_failure'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        r = auto_merge('.', '7')
        expect('a timeout: fix it, not INFRA', 'INFRA' not in r and 'fix it' in r)
        calls.clear(); g['_host'] = fake(hp={'status': 'running'}, put={'auto_merge': 'kit'})
        expect('kit-emulated merge-when-green: SCHEDULED', merge_word(auto_merge('.', '7')) == 'SCHEDULED')
    finally:
        g.update(saved); time.sleep = sleep0; shutil.rmtree(mt, ignore_errors=True)
    # holdMerge, unreadable tracking, lost intent
    saved = {k: g[k] for k in ('_run', 'remote', 'unmerged_producers', 'kit_path')}
    cfg0, puts = dict(CFG), []
    try:
        g['remote'] = lambda wt: ('gitlab', 'g/web'); g['_run'] = lambda *a, **k: puts.append('called') or '{}'
        hm = [merge_word(auto_merge('.', '7')) for CFG['holdMerge'], CFG['steps'] in ((['web'], 0), (True, 0), ('web', 0), ([], {'buildy': {'merge': 'mr-only'}}))]
        expect('holdMerge list / true / str, mr-only: NOT_MERGED, no host call', hm == ['NOT_MERGED'] * 4 and not puts)
        CFG.pop('holdMerge'); CFG['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}
        fd, bad = tempfile.mkstemp(suffix='.json'); os.write(fd, b'{broken'); os.close(fd)
        w = saved['unmerged_producers']('g/web', '7', lambda r, i: 'merged', tracking=bad); os.remove(bad)
        expect('an unreadable tracking file is a wait', len(w) == 1 and 'unreadable' in w[0][0])
        g['unmerged_producers'] = lambda *a, **k: []
        g['kit_path'] = lambda n: os.path.join(tempfile.gettempdir(), 'no-such-dir-kit', 'x', 'tracking.json')
        err = io.StringIO()
        with _c.redirect_stderr(err):
            _remember_automerge('web!7')
        expect('a lost merge-when-green intent is reported', 'could not record' in err.getvalue())
    finally:
        g.update(saved); CFG.clear(); CFG.update(cfg0)
    sent, run0 = [], g['_run']
    g['_run'] = lambda argv, **k: sent.append(argv[-1]) or sent.append(open(argv[-1], encoding='utf-8').read()) or ''
    try:
        _tracker('comment', '1', 'x' * 300)
    finally:
        g['_run'] = run0
    expect('a 300-char tracker text goes via a temp file, then is removed', sent[1:] == ['x' * 300] and not os.path.exists(sent[0]))
    mrt = with_doc_lines(render_mr_body({'type': 'feat', 'change': 'x', 'summary': 'y', 'localEnv': 'none'}), '')[0] + '- Testing doc: https://d/1\n'
    expect('MR body: the rendered How tested is a table, all sections in order, a doc link the merge gate reads; a bullet list is flagged',
           _how_tested_table(mrt) and not _how_tested_table('## How tested\n- tests pass\n') and all(h in mrt for h in MR_SECTIONS) and doc_link_rx(docs()[0]).search(mrt))
    cfg0 = dict(CFG); CFG.clear(); CFG['gitHostType'] = 'github'
    expect('gitHostType, no gitHost: any origin', host_kind('git.corp.example') == 'github')
    expect('mr_word: PR on a GitHub host', mr_word('git.corp.example') == 'PR')
    CFG.clear(); expect('mr_word: GitLab MR, unknown host MR', (mr_word('gitlab.example.com'), mr_word('x.example')) == ('MR', 'MR')); CFG.update(cfg0)
    _process_selftest(expect, LEGACY_GATES)
    _report_selftest(expect)
    _precheck_selftest(expect)
    _publish_selftest(expect, refused)
    print(f'{fails} failure(s)')
    return 1 if fails else 0


_part('selftest')   # its helpers


# ---- CLI: argument checks, verb dispatch
def _cli():
    global REPORT_TYPE, PROSE_OK, CODE_OK, OVERRIDE, SCOPE, SCOPE_OK, NO_DOCS, QUALITY_OK
    a = sys.argv[1:]
    cmd = a[0] if a else ''
    if cmd in VERBS:   # a plugin verb parses its own arguments
        sys.exit(VERBS[cmd](a[1:]) or 0)
    if cmd == 'cases':   # they parse their own arguments; one arm each (lint flow)
        sys.exit(cases_cmd(agent_arg(a[1:])))
    if cmd == 'render':
        sys.exit(render_cmd(a[1:]))
    if cmd == 'spec':
        sys.exit(spec_cmd(a[1:]))
    if cmd == 'brief':
        sys.exit(brief_cmd(a[1:]))
    # --help never becomes an id; unknown flags and missing args are usage errors
    use_rx = rf'\s+(python -X utf8 devtools\.py )?{re.escape(cmd)}\b'   # the header's ' <verb> ...' lines (evidence --help printed none, tidy-24)
    use = [ln for ln in __doc__.splitlines() if re.match(use_rx, ln)] if cmd else []
    if cmd == 'mr':   # the caps: guessed ones cost refusals (tidy-6)
        use += [f'  {lim}' for lim in (prose_limits('mr-title'), prose_limits('mr-body')) if lim]
        use += [f'  body line required (mr.requiredLines, precheck BODY-LINES): {rx}' for rx in (cfg('mr.requiredLines', None) or [])]
    ARITY = {'finish': 2, 'mr': 3, 'followups': 2, 'merge': 2, 'doc': 2, 'note': 2, 'docgaps': 0, 'relayout': 1, 'evidence': 1, 'selftest': 0}
    if cmd in ('-h', '--help', 'help') or (cmd in ARITY and any(x in ('-h', '--help') for x in a[1:])):   # before flag values: merge --no-docs --help logged a waiver (tidy-29)
        print('\n'.join(use + ([f'  e.g. {USAGE_EXAMPLES[cmd]}'] if cmd in USAGE_EXAMPLES else [])) if use or cmd in USAGE_EXAMPLES else __doc__)
        sys.exit(0)
    opt = {}
    CHECK = cmd == 'mr' and '--check' in a   # the body gates before the push (retro 2026-11-22: 9 mr-body refusals after it)
    DRY = cmd in ('doc', 'evidence') and '--dry-run' in a   # pokey finalize -Check (tidy-6)
    a = [x for x in a if not (CHECK and x == '--check') and not (DRY and x == '--dry-run')]
    for f in ('--type', '--parent', '--folder', '--files-from', '--key', '--mode', '--label', '--run', '--run-id', '--override', '--code-ok', '--quality-ok') if cmd in ('doc', 'evidence', 'docgaps') else ('--prose-ok', '--code-ok', '--ai', '--override', '--spec') + (('--scope', '--scope-ok') if cmd == 'mr' else ('--quality-ok',) if cmd == 'finish' else ()) if cmd in ('finish', 'mr') else ('--override', '--scope', '--scope-ok', '--no-docs', '--head') if cmd == 'merge' else ():
        if f in a[1:-1]:
            i = a.index(f, 1); opt[f] = a[i + 1]; del a[i:i + 2]
        elif len(a) > 1 and a[-1] == f:   # an empty variable left the flag bare: name it, not "unknown option"
            print(f'devtools.py {cmd}: {f} needs a value (an empty variable?)\n' + '\n'.join(use), file=sys.stderr)
            sys.exit(2)
    ARITY['mr'] = 1 if opt.get('--spec') or (opt.get('--scope-ok') and len(a) == 2) else 3   # mr <wt> --scope-ok <id> was 'missing arguments' (tidy-24)
    REPORT_TYPE = (opt.get('--type') or REPORT_TYPE).lower()
    PROSE_OK, CODE_OK, QUALITY_OK = opt.get('--prose-ok') or '', opt.get('--code-ok') or '', opt.get('--quality-ok') or ''
    OVERRIDE = opt.get('--override') or ''
    SCOPE, SCOPE_OK, NO_DOCS = opt.get('--scope') or '', opt.get('--scope-ok') or '', opt.get('--no-docs') or ''
    if PROSE_OK:
        print(f'[prose] --prose-ok: {PROSE_OK}', file=sys.stderr)
    if not cmd:   # agents call it bare to see the verbs: no usage error
        print(f"devtools.py verbs: {', '.join(sorted(set(ARITY) | set(VERBS)))}\n{__doc__}")
        sys.exit(0)
    bad = [x for x in a[1:] if re.match(r'^--?[A-Za-z][\w-]*$', x)]   # every known flag was consumed above
    if cmd not in ARITY or bad or len(a) - 1 < ARITY[cmd]:
        print((f'devtools.py {cmd}: unknown option {bad[0]}' if bad else f'devtools.py {cmd}: missing arguments') if cmd in ARITY
              else f"devtools.py: unknown verb {cmd}: python -X utf8 devtools.py <verb> ... (verbs: {', '.join(sorted(ARITY))})\n{__doc__}", file=sys.stderr)
        print('\n'.join(use) if use else '', file=sys.stderr)
        if cmd in USAGE_EXAMPLES:   # retro 2026-11-17: 7x 'evidence: missing arguments'
            print(f'  e.g. {USAGE_EXAMPLES[cmd]}', file=sys.stderr)
        sys.exit(2)
    if cmd == 'finish':
        from crafty.lib.task_items import STATUS_ROLES   # one role list; onHold is never set
        if len(a) > 4 or (len(a) > 3 and (a[3] not in STATUS_ROLES or a[3] == 'onHold')):   # dec-remove (owner 2026-12-01): no solution text, a status role only
            raise SystemExit(f'finish {a[1]}: no solution argument any more (the solution comment is removed): devtools.py finish {a[1]} <testing doc> [status] --ai <ai doc>. Nothing was written.')
        prior_gate(a[1], '', f'devtools.py finish {a[1]}')
        if 'cases' in (a[2], opt.get('--ai')) and (state_read(task_file(a[1])) or {}).get('cases'):   # retro tidy-3: refusals for a missing human check row
            filled = []
            task_index(a[1], lambda x: filled.extend(cases_fill_checks(x.get('cases') or {})))
            if filled:
                print(f'finish {a[1]}: human check(s) added for NOT_TESTED_LOCAL case(s) {", ".join(filled)}: UI steps from the case; edit with cases add --replace', file=sys.stderr)
        # 'cases': rendered from the cases spec, for a doc process.docs lists; a doc its steps.docs switch turns off: none, any route
        rc = lambda p, k, key: None if p and p != '-' and key in off_under('steps.docs.', cfg=CFG) else (cases_file(a[1], k) if key in {d['key'] for d in docs()} else None) if p == 'cases' else p
        finish(a[1], rc(a[2], 'human', 'testing-doc'), *(a[3:4] or ['review']), ai=rc(opt.get('--ai'), 'ai', 'testing-ai'), ai_src=cases_file(a[1], 'ai') if opt.get('--ai') == 'cases' and (state_read(task_file(a[1])) or {}).get('cases') else opt.get('--ai'))
        print('done')
    elif cmd == 'mr' and opt.get('--spec'):   # title + body rendered (devtools_render.py "render"); a 2nd positional = target
        if len(a) > 3:
            raise SystemExit('mr --spec <mr.json>: no title or body arguments (both are rendered); only <worktree> [target]')
        s = load_spec(opt['--spec'])
        if gaps := [x for x in spec_gaps(s, 'mr-body') if not (s.get('title') and x in ('type', 'change'))]:   # a given title needs no type / change
            raise SystemExit(f'mr spec refused: missing {", ".join(gaps)}')
        print(mr_create(a[1], mr_spec_title(s), render_mr_body(s), *(a[2:3] or [None]), check=CHECK))
    elif cmd == 'mr' and len(a) == 2:   # mr <wt> --scope-ok <id>: the open MR's area again with that word
        print(mr_scope_ok(a[1]))
    elif cmd == 'mr':
        print('WARN devtools.py mr: a hand-written title / body; render them: mr <wt> --spec <mr.json> (templates.md "MR spec")', file=sys.stderr)
        print(mr_create(a[1], a[2], _body(a[3]), *(a[4:5] or [None]), check=CHECK))
    elif cmd == 'followups':   # each finding to its MR (an unnamed MR: every MR)
        items, urls = findings_list(json.load(open(a[1], encoding='utf-8-sig'))), a[2:]
        for u in urls:
            new = followups(of_mr(items, u, urls), u)
            print(f'followups {u}: {len(new)} added' + ''.join(f'{chr(10)}  - {b}' for b in new))
    elif cmd == 'merge':   # merge now / arm merge-when-green; waits <= 90 s
        res = auto_merge(a[1], a[2], head=opt.get('--head') or '')
        print(res)
        if merge_word(res) in ('MERGED', 'SCHEDULED'):   # the MR on its task's links block
            link_mrs(mt := _mr_task({}, remote(a[1])[1], str(a[2]).rsplit('!', 1)[-1].lstrip('#')))
        if merge_word(res) == 'MERGED':   # the task's last MR: promoted at once (rechy-5: merge -> promoted p90 156 min)
            track_now(mt)
        sys.exit(0 if merge_word(res) in ('MERGED', 'SCHEDULED') else 1)   # 1: refused, conflict, wait
    elif cmd == 'selftest':
        sys.exit(selftest())
    elif cmd == 'doc' and DRY:   # the adapter and the title as received
        ADAPTERS['report'].get(REPORT_TYPE) or no_report_adapter()
        print(json.dumps({'dryRun': 'ok', 'type': REPORT_TYPE, 'title': a[1]}))
    elif cmd == 'doc':
        title, path = a[1], a[2]
        if (dk := (opt.get('--key') or '').rpartition(':')[2]) in ('testing-doc', 'testing-ai') and dk not in {d['key'] for d in docs()} and (
                path == 'cases' or dk in off_under('steps.docs.', cfg=CFG)):   # steps.docs.<key> off: a file route too
            print(f'devtools.py doc: {dk} is not in process.docs (or its steps.docs switch is off): not published (the cases spec keeps the record)')
            if QUALITY_OK and _pub_read(opt.get('--key') or '').get('rounds'):   # an AI doc published earlier: the waiver merge reads
                _pub_update(opt['--key'], qualityWaived=QUALITY_OK, waivedRounds=len(_pub_read(opt['--key'])['rounds']))   # a later round is judged again
                kitlog('calls', 'quality-override', {'key': opt['--key'], 'gaps': ['recorded without a publish'], 'reason': QUALITY_OK})
                print(f'devtools.py doc: --quality-ok recorded on {opt["--key"]} for the merge check: {QUALITY_OK}')
            sys.exit(0)
        if path == 'cases' and (opt.get('--key') or '').rpartition(':')[2] in ('testing-doc', 'testing-ai'):   # rendered from the cases spec
            path = cases_file(opt['--key'].rpartition(':')[0], {'testing-doc': 'human', 'testing-ai': 'ai'}[opt['--key'].rpartition(':')[2]])
        if os.path.isfile(title) and not os.path.isfile(path):   # swapped order: doc <file> "<title>"
            title, path = path, title
        if not os.path.isfile(path):
            print(f'devtools.py doc: file not found: {path} - write it first (nothing was published)', file=sys.stderr)
            sys.exit(2)
        if opt.get('--mode') not in (None, 'append', 'replace'):
            print('devtools.py doc: --mode append|replace', file=sys.stderr)
            sys.exit(2)
        if (opt.get('--key') or '').rpartition(':')[2] in ('testing-doc', 'testing-ai') and not opt.get('--run'):   # a dev round's task doc
            doc_prior(opt['--key'])
        print(publish(opt['--key'], title, path, *(a[3:4] or [None]), mode=opt.get('--mode'), label=opt.get('--label') or '',
                      run=json.load(open(opt['--run'], encoding='utf-8-sig')) if opt.get('--run') else None, run_id=opt.get('--run-id') or '') if opt.get('--key')
              else make_doc(title, path, *(a[3:4] or [])))
    elif cmd == 'note':
        print(mr_note(a[1], a[2]))
    elif cmd == 'docgaps':
        if not (opt.get('--key') and opt.get('--run')):
            print('devtools.py docgaps --key <task>:testing-doc --run <cells.json> [--run-id <id>]', file=sys.stderr)
            sys.exit(2)
        rec = _pub_read(opt['--key']); rounds = rec.get('rounds') or []   # earlier runs of the newest version cover rows too; --run-id: not its own earlier publish
        print('\n'.join(run_gaps(rounds[-1]['body'], json.load(open(opt['--run'], encoding='utf-8-sig')),
                                 [r for r in rec.get('runs') or [] if _after(r, rounds[-1]) and not (opt.get('--run-id') and r.get('id') == opt['--run-id'])]) if rounds else []))
    elif cmd == 'relayout':
        for ref in a[1:]:
            print(relayout(ref))
    elif cmd == 'evidence':
        ff = open(opt['--files-from'], encoding='utf-8-sig').read().splitlines() if opt.get('--files-from') else []   # one path per line: no command-line limit
        print(json.dumps(make_evidence(a[1], a[2:] + [x for x in ff if x.strip()], opt.get('--folder') or None, opt.get('--parent') or None, opt.get('--key'), dry=DRY)))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(audited('devtools.py', sys.argv[1:], _cli, task_of_branch))   # task_of: the task clock's worktree -> task
