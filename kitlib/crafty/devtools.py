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
  merge-when-green, waits <= 90 s; last line: a merge_word (HELD: the target branch deploys to production / critical and no owner's merge
  word names the MR; NOT_MERGED also: a bug fix with no local repro in its AI doc,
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
Sections: L54-93 config · L95-187 run · L190-401 tracker · L404-699 process · L702-767 git host · L770-894 scope · L897-1225 MR ·
  L1228-1329 republish · L1332-1669 artefact verbs · L1672-1687 plugins · L1690-1843 CLI
Config (..\\kit.local.json): "tracker" (crafty.py tracker, default none), "reports" + "driveParent" (doc / evidence:
kit.example.json reports._readme), "gitHost" / "githubHost".
"""
import contextlib, difflib, fnmatch, glob, html, importlib.machinery, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, time, zlib
from datetime import datetime, timezone

KIT = os.path.dirname(os.path.abspath(__file__))
KIT_DIR = os.path.dirname(os.path.dirname(KIT))   # the kit (.claude)
os.environ['GIT_OPTIONAL_LOCKS'] = '0'   # probes never rewrite the index
sys.path.insert(0, os.path.join(KIT_DIR, 'kitlib', 'bossy'))
from kitbag import kit_path, kit_param, kit_stamp, locked, audited, state_read, state_write, task_index, task_file, read_tracking, kitlog, owner_active, step, plugin, resolve_config, config_layers, run as kit_run, param_obs   # shared
from _kit.steps import off_under, step_on   # noqa: E402  (kitbag put kitlib on the path)
from _kit import config as kconfig, docs as kdocs, host as khost, log as klog, net as knet, proc as kproc   # noqa: E402
from _kit import stops   # noqa: E402
from _kit.paths import glob_rx as _glob_rx   # noqa: E402
from _kit.tracker import is_task_id   # noqa: E402


# ---- config: the settings layers (a kit worktree reads the main clone's), report adapters, plugin verbs
CFG = resolve_config(config_layers(KIT_DIR))   # org < personal < machine (SETUP.md "Org layer")
try:   # vocab.json: the built-in vocabulary _kit reads too (statuses, tracker vendors, testing docs)
    VOCAB = json.load(open(os.path.join(KIT, 'vocab.json'), encoding='utf-8'))
except Exception:
    VOCAB = {}


def cfg(path, default=None):
    """CFG's value at a dotted path; missing / None / '' / [] -> default (_kit.config.setting over this module's CFG)."""
    v = kconfig.cfg_at(CFG, path)
    return default if kconfig.unset(v) else v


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
TRANSIENT = re.compile(knet.TRANSIENT)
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
        p = kproc.run_exe(str(cmd[0]), cmd[1:], timeout=left, cwd=cwd)   # a timeout ends the whole tree: a grandchild held the pipe (3 s took 25 s)
        out, rc, hung = '\n'.join(x for x in (p.out, p.err) if x).strip(), p.code, p.timed_out
        if hung:
            out, hangs = f'error: timed out after {left} s', hangs + 1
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


def decide_check(args):
    """bossy.py decide check <args> -> its output. A timed-out lookup stops here: an empty answer read as "no word" refused a merge."""
    out = _run([*PY, os.path.join(KIT_DIR, 'kitlib', 'bossy', 'bossy.py'), 'decide', 'check', *args], write=False)
    if out.startswith('error: timed out after '):
        raise SystemExit(kproc.LOOKUP_TIMED_OUT)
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
    if not is_task_id(tid):
        return {}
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
            if not kinds:
                raise RuntimeError('templates.md "Writing standards" not read')
            found = prose_check(kind, text, kinds[kind], banned) if kind in kinds else []
        except Exception as e:
            print(f'[prose] {kind} UNCHECKED ({e}): run python -X utf8 {os.path.join(KIT_DIR, "kitlib", "bossy", "kitbag.py")} prose --kind {kind} <file>', file=sys.stderr)
            from _kit.os_ import PROSE_UNRUN
            return [f'{PROSE_UNRUN}: {e}']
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
        from _kit.os_ import prose_unrun
        if why := prose_unrun(found):
            raise SystemExit(f'[prose] {kind} refused: {why}. Nothing was written.')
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


# ---- process: gates + testing docs (crafty lib/process_gates.py over this run's CFG; configuration.md process)
def docs():
    """process_gates.process_docs, headerRx in Python's form -> [{key, label, mrLabel, linkRx, headerRx, required, columns, urlOnly}]."""
    from crafty.lib.process_gates import process_docs
    return [{**d, 'headerRx': py_rx(d['headerRx'])} for d in process_docs(cfg=CFG)]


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
    """process_gates.process_gate over this run's CFG and BUILTIN_GATES -> (ok, why, how)."""
    from crafty.lib import process_gates
    r = process_gates.process_gate(gate, payload, gate_mode(gate), gate_how(gate), BUILTIN_GATES)
    return r['ok'], r['why'], r['how']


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
        if not ok and loop_gate(f'finish {tid}', ev, tid):
            return False, f'the local test loop is {"at " + repr(ev) if ev else "not recorded"}, not PASS (crafty.py checkpoint -Step loop -Item {tid} -Evidence "round <n> PASS")'
    t, ts = p['t'], p['ts']
    rd = lambda f: open(f, encoding='utf-8').read()
    url_key = lambda u, kind: (_pub_key_of(u) if u and not os.path.isfile(u) else '') or f'{tid}:{kind}'   # a parent's doc (area subtask): its own rounds
    ak, hk = url_key(ai, 'testing-ai'), url_key(guide, 'testing-doc')
    rounds = _pub_read(ak).get('rounds') or []
    if not ai and 'testing-ai' in off_under('steps.docs.', cfg=CFG):   # AI doc off: the doc given, else the task's latest rendered one, never a stale published round
        ai = next((f for f in (p.get('ai_src'), doc_path(f'{tid}-ai', create=False)) if f and os.path.isfile(f)), None)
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
    sd = (ts.get('spec') or {}).get('docs') or {}
    ai, guide = ai or sd.get('testing-ai') or sd.get('ai'), guide or sd.get('testing-doc') or sd.get('human')
    from crafty.lib import task_items
    if task_items.is_group(untag(par)):   # a category group holds no docs: the area task's own feature does
        par = task_items.feature_of(untag(tid))
        if not par:
            return ai, guide, ts
    pk = untag(par)
    ai = ai or _pub_read(f'{pk}:testing-ai').get('url')
    guide = guide or _pub_read(f'{pk}:testing-doc').get('url')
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
    rp = doc_path(f'{sk}-{ck}', create=False)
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
    if 'goals' not in off and (gaps := spec_trace_gaps(tid)):   # every spec rule is proven by a case (templates.md "Spec"); steps.docs.goals off: no cases spec, no proof gate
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
    order_hint(tid)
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


def order_hint(tid):
    """A task with MRs in several repos and no mergeAfter pair: print the call that registers the order (a hint, no gate)."""
    e = (read_tracking().get('tasks') or {}).get(untag(tid)) or {}
    repos = sorted({str(r).split('!')[0] for r in e.get('mrs') or []})
    if len(repos) > 1 and not e.get('mergeAfter'):
        print(f'[finish] {tid}: MRs in {", ".join(repos)} and no merge order: if one must merge first, bossy.py track add -Task {untag(tid)}'
              f' -MergeAfter "<consumer>!<iid>><producer>!<iid>"', file=sys.stderr)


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
        out = _run([*PY, DEV, 'host', verb, '@' + p], write=verb in ('mr.create', 'mr.update', 'mr.merge', 'mr.unauto', 'mr.labels', 'mr.note', 'ci.play'))
    finally:
        os.remove(p)
    if verb == 'ci.log':
        return out
    v = next((x for ln in reversed(out.splitlines()) if (x := _json_or_none(ln)) is not None), None)   # a warning may follow the answer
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
    for k in [['-Item', branch]] + ([['-Mrs', ref]] if ref else []):
        word = decide_check([*(['-Id', SCOPE_OK] if SCOPE_OK else []), '-Gate', 'scope', '-MaxHours', str(int(kit_param('decide.scopeWordHours'))), *k, '-Branch', branch, '-Files', ','.join(out)])
        if word.startswith('WORD '):
            kitlog('calls', 'scope-override', {'what': what, 'branch': branch, 'mr': ref, 'decision': SCOPE_OK or (word.split() + ['', ''])[1], 'outside': out[:20]})
            return ''
    return (f'{what} refused: {len(out)} file(s) outside the area ({", ".join(globs)}): {", ".join(out[:12])}{" ..." if len(out) > 12 else ""}.'
            f' Revert them (a product bug in a test-only area: pin today\'s behaviour, decide ask); an owner-approved exception:'
            f' bossy.py decide record -Gate scope -Item {branch} ..., then --scope-ok <id>; or the owner\'s question box, asked exactly: May {branch} edit {", ".join(out)}? (decide record -Gate other -Source askuser)')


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
    r = kproc.git(worktree, '-c', 'core.quotepath=false', 'diff', '--name-only', f'origin/{base}...HEAD')
    if r.code:   # git's messages are no file names
        raise SystemExit(f'changed files against origin/{base} not read: {(r.err or r.out)[:200]}: git fetch origin {base}, then again')
    return r.out.splitlines()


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
            fs = []
            for b in [r['target']] + [t['branch'] for t in r.get('targets') or []]:
                with contextlib.suppress(SystemExit):   # a line not fetched here is no candidate
                    fs.append(changed_files(worktree, b))
            tg = resolve_target(r, min(fs, key=len, default=[]))   # the line the branch was cut from has the fewest changed files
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
    try:
        return [f for f in changed_files(worktree, tgt) if UI_FILES.search(f.strip())]
    except SystemExit as e:   # a warning's check never stops the MR
        print(f'[mr] UI line not checked: {e}', file=sys.stderr)
        return []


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


def checkout_of(repo):
    """The checkout of the repos[] row with this name or alias (exact); '' when none."""
    return next((r.get('checkout') for r in CFG.get('repos') or [] if isinstance(r, dict) and repo in [r.get('name')] + list(r.get('aliases') or [])), '')


def _ref_path(host, repo):
    """A tracked ref's repo -> its host path: as is with a '/', gitHostGroup/<repo>, else the origin of repos[] <repo>'s checkout."""
    if '/' in repo:
        return repo
    if host == 'gitlab' and host_group():
        return f"{host_group()}/{repo}"
    co = checkout_of(repo)
    return remote(co)[1] if co and os.path.isdir(co) else repo


def with_siblings(body, tid, own=''):
    """A body's 'Sibling MRs:' line gains the task's other tracked MRs (own: this MR's ref, any repo path form)."""
    key = lambda r: str(r).split('/')[-1].lower()
    refs = [m for m in ((read_tracking().get('tasks') or {}).get(untag(tid)) or {}).get('mrs') or [] if key(m) != key(own)] if tid else []
    def has(m, s):   # repo!n, a longer path or the MR's URL
        repo, _, n = key(m).partition('!')
        if not n:   # a number-only tracked ref
            return re.search(rf'(?<![\w.!/-]){re.escape(repo)}(?!\d)', s)
        return re.search(rf'(?i)(?<![\w.-]){re.escape(repo)}(?:!|/(?:-/)?(?:merge_requests|pull)/){n}(?!\d)', s)
    def fill(x):   # a filled line gains the MRs raised since
        miss = [m for m in refs if not has(m, x[2])]
        return x[1] + ', '.join(([] if x[2] == 'none' else [x[2]]) + [link_refs(m) for m in miss])
    return re.sub(r'(?m)^(- \*\*Sibling \w+:\*\* )(.*?)(?=\r?$| \(merge order| · \*\*)', fill, body) if refs else body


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
            new = with_siblings(with_doc_lines(old, tid)[0], tid, ref)
            if new != old and (_host('mr.update', type=host, repo=path, n=r[1], title=m.get('title') or '', body=new) or {}).get('web_url'):
                done.append(ref)
            else:
                new = old
        if states is not None:
            states.append((ref, m['state'], all(doc_link_rx(d).search(new) for d in need)))
    return done


def push_new(worktree, src):
    """An open MR gets the commits its branch on origin lacks (crafty.py wt push); a refused push refuses the mr call: its text never names code the MR lacks."""
    kproc.git(worktree, 'fetch', '-q', 'origin', src)
    if kproc.git(worktree, 'merge-base', '--is-ancestor', 'HEAD', f'refs/remotes/origin/{src}').code == 0:
        return
    r = kproc.run_exe(kproc.python_exe(), ['-X', 'utf8', DEV, 'wt', 'push', '-Dir', os.path.abspath(worktree)], timeout=600)   # param-ok: hang bound; push-ok: wt push asks the stops itself
    if r.code:
        raise SystemExit(f'mr refused: the open MR from {src} lacks commits of {worktree}, and wt push failed (exit {r.code}): {(r.err or r.out)[-500:]}\nnext: crafty.py wt push -Dir {worktree}, then mr again')
    print(f'[mr] pushed {src}: the open MR lacked its new commits', file=sys.stderr)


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
        if bad := globals().get('title_gap', lambda *a: '')(worktree, title):   # precheck's TITLE rule, else refused after the push
            raise SystemExit(f'mr refused: {bad}. Nothing was opened.')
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
    body_md = with_siblings(body_md, task_of_branch(src), f"{proj}!{old.get('iid') or old.get('number')}" if old else '')
    if old:
        push_new(worktree, src)
        now = _host('mr.get', type=host, repo=proj, n=old.get('iid') or old.get('number'))
        if not (isinstance(now, dict) and now.get('title')):   # a rewrite blind to the old body drops its follow-ups
            raise SystemExit(f'mr: {old["web_url"]} is open from {src}, its body was not read ({str(now)[:200]}): the commits are pushed, the body is as it was; run mr again')
        body_md = keep_sections(body_md, now)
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
    """The findings for one MR: those naming it (its URL or <repo>!<n>; /5 is not /55; as buildy.js followUps), and those naming none of urls."""
    def hit(f, u):
        s, own = str(f.get('mr') or ''), _norm_ref(u)
        same = lambda r: r and r[1] == own[1] and ('/' + r[0].lower()).endswith('/' + own[0].lower().rsplit('/', 1)[-1])
        return re.search(re.escape(u) + r'(?!\d)', s) or own and any(same(_norm_ref(x)) for x in re.findall(r'\w+://[^\s,)]+|[\w./-]+!\d+', s))
    return [f for f in items if hit(f, url) or not any(hit(f, u) for u in urls)]


CUT = ' [cut: the rest is in the review]'


def body_section(body, name):
    """The match of an MR body's "## <name>" section (group 1: its text), up to the next heading, the footer or the end."""
    return re.search(rf'(?ms)^## {re.escape(name)}[ \t]*\n(.*?)(?=^## |' + (f'^{re.escape(FOOTER)}|' if FOOTER else '') + r'\Z)', body)


def add_to_section(body, name, lines):
    """The body with <lines> at the end of its "## <name>" section (a new one: above the footer)."""
    add = ''.join(f'{x}\n' for x in lines)
    if sec := body_section(body, name):
        return body[:sec.end(1)].rstrip('\n') + '\n' + add + '\n' + body[sec.end(1):].lstrip('\n')
    cut = body.rfind(FOOTER) if FOOTER and FOOTER in body else len(body)
    return body[:cut].rstrip() + f'\n\n## {name}\n' + add + ('\n' + body[cut:] if cut < len(body) else '')


def keep_sections(body, mr):
    """A newly rendered body plus what others wrote into the open MR's one: the lines of "## Follow-ups" and "## Notes" (mr_note); a doc line only
    when the new body has none of that doc."""
    old, dk = str(mr.get('description') or mr.get('body') or '').replace('\r\n', '\n'), docs()
    for name in ('Follow-ups', 'Notes'):
        sec, own, have = body_section(old, name), body_section(body, name), body.split('\n')
        rows = lambda s: re.sub(r'(?m)^(\|.*)\n(?=\|)', '\\1\0', s).split('\n')   # a table counts whole
        here = rows(own.group(1)) if own else []
        lost = [x for x in (rows(sec.group(1).strip('\n')) if sec else []) if not x.strip() or x not in here and not x.startswith('Tags: ')
                and not any(doc_label_rx(d).match(x) and any(doc_label_rx(d).match(h) for h in have) for d in dk)]
        add = '\n'.join(lost).strip('\n').replace('\0', '\n').split('\n')
        body = add_to_section(body, name, ['', *add] if add[0][:1] == '|' else add) if any(x.strip() for x in lost) else body
    return body


def followups(findings, url):
    """Non-blocking review findings -> a bullet each under the MR body's "## Follow-ups" (above the footer), a repeat once -> the
    bullets added"""
    host, proj, iid, mr = _mr_read(url, 'followups')
    body, key = str(mr.get('description') or mr.get('body') or '').replace('\r\n', '\n'), lambda s: re.sub(r'\W+', ' ', s.split(': ', 1)[-1].replace(CUT, '')).strip().lower()
    sec = body_section(body, 'Follow-ups')
    seen, new = {key(b) for b in re.findall(r'(?m)^- (.+)$', sec.group(1) if sec else '')}, []
    for f in findings:   # revy keys too (retro tidy-14)
        loc = f"{f['file']}{':' + str(f['line']) if f.get('line') else ''}" if f.get('file') else str(f.get('where') or '-')
        txt = ' -> '.join(x for x in (' '.join(str(f.get('problem') or f.get('evidence') or '').split()), ' '.join(str(f.get('change') or '').split())) if x)
        b = f"{f.get('severity') or 'should-fix'}: `{loc}`: {txt if len(txt) <= 300 else txt[:300] + CUT}"
        if txt and key(b) not in seen:
            seen.add(key(b)); new.append(b)
    if not new:
        return []
    up = _host('mr.update', type=host, repo=proj, n=iid, title=mr['title'], body=add_to_section(body, 'Follow-ups', [f'- {b}' for b in new]))
    if not (isinstance(up, dict) and up.get('web_url')):
        raise SystemExit(f'followups: {url} not updated ({str(up)[:200]}): add these by hand under "## Follow-ups":\n' + '\n'.join(f'- {b}' for b in new))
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
    """One line on an MR / PR (a doc link, never code): git-host mr.note (a comment), else a bullet under the body's "## Notes" (parity fallback; mr --spec keeps it)."""
    host, proj, iid, mr = _mr_read(url, 'note')
    r = _host('mr.note', type=host, repo=proj, n=iid, body=text)
    if isinstance(r, dict) and r.get('note'):
        return f'note {url}: comment {r["note"]}'
    if not (isinstance(r, dict) and re.search(r'UNSUPPORTED|no adapter or verb', str(r.get('raw') or ''))):   # refused or timed out: a body line would say "no comments", or say it twice
        raise SystemExit(f'note: {url} got no comment ({str(r)[:200]}): look at the MR, then run it again if the line is not there')
    b = str(mr.get('description') or mr.get('body') or '').replace('\r\n', '\n').rstrip()
    if text in b:
        return f'note {url}: already in the body'
    up = _host('mr.update', type=host, repo=proj, n=iid, title=mr['title'], body=add_to_section(b, 'Notes', [f'- {text}']))
    if not (isinstance(up, dict) and up.get('web_url')):
        raise SystemExit(f'note: {url} not updated ({str(up)[:200]}): add this line by hand: {text}')
    return f'note {url}: body line (no mr.note on {host})'


_part('merge')


_part('publish')


# ---- republish: relayout, kept tags, evidence commands (docs, publish, testing-doc quality: devtools_publish.py)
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
    if rest and rest[-1] in ('--fix', '--bugs', '--retest'):
        raise SystemExit(f'cases {verb}: {rest[-1]} needs a value')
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
    if verb == 'add' and 'goals' not in off_under('steps.docs.', cfg=CFG) and (sg := spec_trace_gaps(tid)):
        print(f'WARN cases {tid}: spec S-id(s) {", ".join(sg)} have no check or case citing them ("spec"); finish refuses until then', file=sys.stderr)
    return 0


def spec_cmd(a):
    """spec write <task|subject> <spec.json> [--subject] [--by <who>] · questions <key> · link <task> <subject> [--ids S1,S2]
    · trace <task> · show <task|subject> [--rules [--all] | --ids S1,S2 | --part <name> [--fields a,b] [--all]] · retire <task|subject> --reason <why> · template [feature|bug|subject] · setup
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
            full = opt.get('ids') or '--all' in a   # --rules alone: rule texts; acceptance and the sibling list on --all (562 tokens x 369 calls a day, ctx round 7)
            print('\n'.join(f'{i} {" ".join(str(rl[i].get("text") or "").split())}' + (f' | {" ".join(str(rl[i].get("acceptance") or "").split())}' if full else '') for i in want if i in rl))
            if opt.get('ids'):   # one rule's whole read: its edges and tests too
                print('\n'.join(f'  {k[:-1]} {i}: {json.dumps({x: y for x, y in e.items() if x != "rule"}, ensure_ascii=False)}' for k in ('edges', 'tests')
                                for e in rec['data'].get(k) or [] if isinstance(e, dict) for i in [str(e.get('rule'))] if i in want))
            print('\n'.join(f'OPEN {g.split()[1]}' for g in spec_decision_gaps(key)))
            rest_ids = [] if opt.get('ids') else [i for i in rl if i not in want and rl[i].get('status') != 'removed']
            if rest_ids or not full:   # never a silent drop: the head always names --all
                print(f'OTHER S-ids of the spec (a sibling task\'s, not this one\'s): {", ".join(rest_ids)}' if full else
                      f'OTHER S-ids of the spec: {len(rest_ids)} (acceptance and this list: --rules --all; one rule whole: --ids S1)')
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
    """render <kind> <spec.json> [<out file>] [--conventional]: the artefact's text on stdout or into the file (kinds: RENDERERS); refused on
    spec gaps. --conventional: a commit subject <type>(<scope>): <change> whatever commitFormat says (a kit tree's commit: wt commit)."""
    conv, a = '--conventional' in a, [x for x in a if x != '--conventional']
    if len(a) < 2 or a[0] not in RENDERERS:
        print(f'usage: devtools.py render {"|".join(RENDERERS)} <spec.json>', file=sys.stderr)
        return 2
    if a[0] == 'wave-brief' and len(a) < 3:
        print('usage: devtools.py render wave-brief <spec.json> <brief.md> (contracts + /buildy args land beside it)', file=sys.stderr)
        return 2
    con = {'contractsFile': os.path.basename(os.path.splitext(a[2])[0]) + '.contracts.md'} if a[0] == 'wave-brief' else {'conventional': True} if conv else None   # the file wave_files writes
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
    rows, hd = [], None   # rows of every table headed like the caller's ('Agent'): who each '# ' section names
    for i, x in enumerate(lines):
        hd = None if not x.startswith('|') else cells(x)[0].lower() if hd is None else hd
        if hd == cells(lines[top])[0].lower() and x.startswith('|') and i > 0 and lines[i - 1].startswith('|') and not re.match(r'^\|[\s:|-]+\|?$', x):
            rows.append(i)
    names = lambda g, who: any(g[0] <= i < g[1] and cells(lines[i])[0] in who for i in rows)
    others = {cells(lines[i])[0] for i in rows} - {a[1]}   # a section naming only other agents (bugbrief files: ~2k tokens each per agent)
    skip = [g for g in segs if names(g, others) and not names(g, {a[1]})]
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


_part('selftest')   # its helpers


# ---- CLI: argument checks, verb dispatch
def forward_crafty(a):
    return subprocess.run([sys.executable, '-X', 'utf8', os.path.join(KIT, 'crafty.py'), *a]).returncode


def _cli():
    global REPORT_TYPE, PROSE_OK, CODE_OK, OVERRIDE, SCOPE, SCOPE_OK, NO_DOCS, QUALITY_OK
    a = sys.argv[1:]
    cmd = a[0] if a else ''
    if cmd == 'checkpoint':   # the step-end call, often typed on devtools.py: run it, not a hint and a second call
        sys.exit(forward_crafty(a))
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
    if cmd not in ARITY and (cmd in ('prior', 'diff', 'dir') or (cmd, a[1] if len(a) > 1 else '') in (('tracker', 'view'), ('tracker', 'comments'), ('wt', 'status'), ('wt', 'list'))):
        sys.exit(subprocess.run([*PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'crafty.py'), *sys.argv[1:]]).returncode)
    bad = [x for x in a[1:] if re.match(r'^--?[A-Za-z][\w-]*$', x)]   # every known flag was consumed above
    if cmd not in ARITY or bad or len(a) - 1 < ARITY[cmd]:
        print((f'devtools.py {cmd}: unknown option {bad[0]}' if bad else f'devtools.py {cmd}: missing arguments') if cmd in ARITY
              else f'devtools.py: {cmd} is a crafty.py verb: python -X utf8 crafty.py {cmd} ...' if cmd in ('wt', 'scope', 'stack', 'check', 'gate', 'tracker', 'prior', 'pipes', 'host', 'guard', 'dir', 'runtime', 'local', 'phase', 'diff', 'env')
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
        if opt.get('--key'):
            print(publish(opt['--key'], title, path, *(a[3:4] or [None]), mode=opt.get('--mode'), label=opt.get('--label') or '',
                          run=json.load(open(opt['--run'], encoding='utf-8-sig')) if opt.get('--run') else None, run_id=opt.get('--run-id') or ''))
        else:
            with _going(f'doc {title}'):
                print(make_doc(title, path, *(a[3:4] or [])))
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
