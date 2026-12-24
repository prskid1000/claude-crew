"""bossy shared helpers (task normalization, item ID extraction) and thin _kit wrappers
(clock, params, leases, status with the '_file' alias); new code imports _kit directly.
Usage: from bossy.lib import util. Exit codes: none (library).
Sections: L19-28 time · L31-59 files · L62-90 params · L93-198 tasks"""
import datetime, json, os, re, sys
import os.path as osp

from _kit import clock, config, host, jsonio, locks, paths, proc
from _kit.fmt import ps_num as _num   # noqa: F401  (value form: 90 not 90.0)
from _kit.leases import holder_alive, pause_covers   # noqa: F401
from _kit.params import param   # noqa: F401
from _kit.status import read_json_files as _read_json_files
from _kit.tracker import task_tag_rx   # noqa: F401

parse_at = clock.parse   # a stored or ps1-written time -> aware datetime; None when empty or unparsable
minutes_since = clock.minutes_since


# ---- time: stored stamps (UTC ISO 'Z') <-> aware datetimes
def now():
    """Return current time from KIT_NOW (test override) or UTC-aware local clock."""
    return clock.now().astimezone(datetime.timezone.utc)


def hhmm(v):
    """([datetime]$x).ToString('HH:mm'): local time."""
    t = parse_at(v)
    return t.astimezone().strftime('%H:%M') if t else ''


# ---- files: folders of JSON state
def read_json_files(d, pattern='*.json', max_age_hours=0):
    """Read JSON files from a state directory with `_file` path annotation."""
    return [{**o, '_file': o.get('file')} if isinstance(o, dict) else o for o in _read_json_files(d, pattern, max_age_hours)]


def write_state(path, data):
    """Write state atomically for an entry loaded by `read_json_files` (stripping `_file`)."""
    jsonio.write_state(path, {k: v for k, v in data.items() if k != '_file' and not (k == 'file' and v == data.get('_file'))})


def update_entry(path, change):
    """Update-BoardEntry: locked read -> change(entry) -> written unless change returns None. Returns the written entry or None."""
    with locks.locked(path):
        if not osp.exists(path):
            return None
        e0 = jsonio.read_json(path)
        if not isinstance(e0, dict):
            return None
        n0 = change(e0)
        if n0 is not None:
            write_state(path, n0)
        return n0


def append_jsonl(path, row):
    os.makedirs(osp.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')


# ---- params: resolve numeric param as float
def fparam(key, default=None, context=''):
    """A param as a float; default None = the registry default (was 0.0: every unset key read 0), 0.0 when none."""
    try:
        return float(param(key, default, context))
    except (TypeError, ValueError):
        return float(default or 0)


def active_pause(run, agent=''):
    """The newest open stop (or old pause) that covers run, or its agent."""
    from _kit import stops
    ps = [p for p in stops.open_holds() if pause_covers(p, run, agent)]
    ps.sort(key=lambda p: parse_at(p.get('at')) or now())
    return ps[-1] if ps else None


def checkpoint(agent, run=''):
    """Read latest checkpoint JSON for agent/run, or None."""
    return jsonio.read_json(paths.checkpoint_file(agent, run))


def area_checkpoint(area, runs):
    """The checkpoint of a workflow area in one of these runs: its devy joins as devy-<area> (buildy RID)."""
    return next((c for r in runs for a in (f'devy-{area}', area) if (c := checkpoint(a, str(r))) and c.get('run') in runs), None) or {}


def resume_brief_file(agent, run=''):
    return re.sub(r'\.json$', '-brief.md', paths.checkpoint_file(agent, run))


# ---- tasks: ids in item lists
def norm_task(t):
    """NormTask: a title -> its tagged id, an MR ref -> '', the tracker tag off; placeholders (<task>, TBD, x) -> ''."""
    s = str(t or '').strip().strip('\'"').strip()
    if re.search(r'\s|!\d+$', s):
        rx = task_tag_rx()
        m = re.search(rx, s, re.I) if rx else None
        s = (m.groupdict().get('id') or '') if m else ''
    tag = config.conf().tracker_tag
    if tag:
        s = re.sub('^' + re.escape(tag), '', s, flags=re.I)
    if re.fullmatch(r'(?i)(0+|-+|x+|none|null|undefined|n/?a|tbd|todo|task|id|task-?id|placeholder|<[^>]*>|\{[^}]*\})?', s):
        return ''
    return s


def mr_ref(m):
    """An MR URL -> '<repo>!<n>'; 'group/repo!n' -> 'repo!n'; else trimmed. Every group goes: decisions store the short form
    (host.norm_ref, the tracked form, drops gitHostGroup only and maps repoAliases)."""
    s = str(m or '').strip()
    if u := host.mr_url_parts(s):
        return f"{u['repo'].split('/')[-1]}!{u['n']}"
    return re.sub(r'^[\w./-]+/(?=[\w.-]+!\d+$)', '', s)


def id_alias(i, d):
    """dec-12 <-> dec-0012, whichever <id>[.json|.md] exists in d; else i."""
    from crafty.lib import task_items
    return task_items.resolve_id_alias(i, d)


def has(x, xs):
    """Membership: strings compare case-insensitively."""
    lx = str(x).lower() if isinstance(x, str) else x
    return any((str(y).lower() if isinstance(y, str) else y) == lx for y in (xs or []))


def emit(x):
    """Print a ported function's output: a str, lines, or nothing (None)."""
    if x is None:
        return
    try:
        for line in ([x] if isinstance(x, str) else x):
            print(line)
    except BrokenPipeError:   # the reader stopped (| head): done, exit 0 (retro tidy-20: decide list | head)
        import sys
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())   # the exit flush writes nowhere
        sys.exit(0)


def git(*args, cwd=None, timeout=300):
    """git -C <cwd> <args> -> ExeResult (code, out, err); out trimmed. A push asks the owner's stops first."""
    if args[:1] == ('push',):
        from _kit import stops
        r = stops.push(cwd or '.', *args[1:], timeout=timeout)
        if r.code and r.err.startswith('STOPPED'):   # a caller that prints only "push FAILED" would hide which stop
            print(r.err, file=sys.stderr)
        return r
    return proc.git(cwd, *args, timeout=timeout)


def kit_cmd(script, args, timeout=900):
    """$KitCmd.<orch|dev|qa|env> <verb> ...: the kit entry run as a child (python), captured -> ExeResult; out holds stdout + stderr."""
    r = proc.kit_cmd(script, *args, timeout=timeout)
    r.out = '\n'.join(x for x in (r.out, r.err) if x)
    return r


def branch_at(d):
    """The branch the work in a worktree belongs to: checked out, inside a rebase the one rebased, with changed files on no branch its slot lease's (a dirty slot is never leased on); '' = nothing says."""
    if b := proc.git_out(d, 'branch', '--show-current'):
        return b
    for x in ('rebase-merge', 'rebase-apply'):
        f = osp.join(d, proc.git_out(d, 'rev-parse', '--git-path', f'{x}/head-name') or '-')
        if osp.isfile(f):
            with open(f, encoding='utf-8', errors='replace') as h:
                b = h.readline().strip()
            return b.removeprefix('refs/heads/') if b.startswith('refs/heads/') else ''
    from _kit import leases
    r = git('status', '--porcelain', cwd=d)
    return str((jsonio.read_json(leases.slot_file(osp.basename(osp.abspath(d)))) or {}).get('branch') or '') if r.code or r.out.strip() else ''


def names_task(branch, tasks):
    """Whether a branch name holds one of these task ids."""
    return any(re.search(rf'(?i)(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])', branch) for t in tasks)


def item_tasks(text):
    """Extract alphanumeric task ID tokens (>=5 chars) from an items string."""
    out = []
    for x in re.split(r'[\s,;()]+', str(text or '')):
        n = norm_task(x)
        if n and re.fullmatch(r'(?i)(?=.*\d)(?=.*[a-z])[\w-]{5,}', n) and n not in out:
            out.append(n)
    return out


def short_task_refs(text, known):
    """Short task refs in an items string ('6d9r' of abc6d9r): a token that ends exactly one known id."""
    out = []
    for x in re.split(r'[\s,;()]+', str(text or '')):
        hit = [k for k in known if len(k) > len(x) and k.lower().endswith(x.lower())] if re.fullmatch(r'(?i)(?=.*\d)(?=.*[a-z])[a-z\d]{4,}', x) else []
        if len(hit) == 1 and hit[0] not in out:
            out.append(hit[0])
    return out
