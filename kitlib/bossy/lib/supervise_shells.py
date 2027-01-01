"""Supervise shells: agents' background shells: the Shells table, ORPHAN / STALLED flags, -AutoFix kills (never a shell whose
agent holds or waits in the land queue), shell owners from transcripts, the shells a leaving agent left behind, and an agent's
process over supervise.procMaxGB: named to it (none for one proven outside the workspace).
Moved from supervise_resources.py (re-exported there).
Usage: imported by supervise_resources (_MOVED) through bossy.lib.hooks; no CLI of its own. Exit codes: none (library).

Sections: L20-512 shells · L515-742 memory"""
import datetime, glob, json, os, re, time
import os.path as osp

from _kit import clock, jsonio, leases, log, paths, proc
from _kit.clock import stored
from _kit.clock import parse as _dt
from bossy.lib import util
from bossy.lib.supervise_resources import (
    IS_WIN, UTC, _json_files, _live, _min, _norm_dir, _norm_path, _p, _within, flag, gate_ledger, held_dirs, land_agents, reap_ok,
    sweep_procs)


# ---- shells: agents' background shells (Shells table, ORPHAN / STALLED, -AutoFix kills)
_GUARDED = re.compile(r'(?s)\A(?:declare -F rg >/dev/null && eval "kit_wide_.*?export -f kit_wide_rg; |(?:grep|rg)\(\) \{ .*?command timeout -k 5 60 .*?return \$r; \}; |egrep\(\) \{ grep -E "\$@"; \}; fgrep\(\) \{ grep -F "\$@"; \}; |'
                      r'declare -F (git|grep|rg) >/dev/null && eval "kit_.*?\(unset [A-Z_ ]+; kit_\1 [^;]*\); \}; |function egrep \{ grep -E "\$@"; \}; function fgrep \{ grep -F "\$@"; \}; )+')   # at the start only: the same text further on is the agent's own
_CUT = re.compile(r'''(?s) \| awk (?:'"'"'|')\{c\+=length\(\$0\)\+1\} NR<=.{1,200}?"kit guard: ".{1,200}?"p"\}(?:'"'"'|')(?:; \(exit \$\{PIPESTATUS\[@\]: -2:1\}\)\Z)?''')   # guard_basetools._told_cut


def shell_command(cl):
    """Extract the inner command body from an eval or -Command / -c shell invocation, without what the guard put before it (its empty input, the
    caller export, its search wrapper guard_localenv.skip_private) and the line cut behind its git steps: no transcript holds that."""
    return _CUT.sub('', _GUARDED.sub('', re.sub(r"""^(?:exec </dev/null; )?(?:(?:export |\$env:)KIT_TRANSCRIPT=('"'"'|')[^'"]*\1; )?""", '', _shell_body(cl))))


def _shell_body(cl):
    c = str(cl or '')
    m = re.search(r"(?s)\beval '(.*)'\s*(<\s*/dev/null\s*)?&&\s*pwd -P", c) or re.search(r"(?s)\beval '(.*)'", c)
    if m:
        return m[1].replace("'\\''", "'").replace('\\"', '"').strip()
    m = re.search(r'(?i)\s-e(?:c|n[a-z]*)?\s+([A-Za-z0-9+/=]{8,})', c)
    if m:
        try:
            import base64
            return base64.b64decode(m[1]).decode('utf-16-le').strip()
        except (ValueError, UnicodeDecodeError):
            pass
    m = re.search(r'(?is)\s-(?:[a-z]?c|Command)\s+(.*)$', c)
    if m:
        s = re.sub(r"^'(.*)'$", r'\1', re.sub(r'^"(.*)"$', r'\1', m[1].strip(), flags=re.S), flags=re.S)
        return s.replace('\\"', '"').strip()
    return re.sub(r'^\s*("[^"]*"|\S+)\s*', '', c).strip()


_PRE = re.compile(r"^\s*(?:(?:cd|Set-Location|pushd|export)\s+(?:\"[^\"]*\"|'[^']*'|[^\s;&]+)[^;&]*|\$env:\w+\s*=\s*[^;&]+)\s*(?:&&|;|$)\s*", re.I)


_TYPED = re.compile(r"""(\binput\b[^\r\n]{0,40}?\s-d\s[^\r\n]{0,80}?\s["']?text["']?(?:\s|[\\`]\r?\n)+)(?:.*[\\`]\r?\n)*.*""")   # a display id in any computed form


def safe_cmd(cmd):
    """A command line as the page, a flag or a log may hold it: no login in it, also not the text typed on a phone (`input text <password>`)."""
    return _TYPED.sub(r'\1[redacted]', re.sub(r"""(\binput["']?(?:(?:\s|[\\`]\r?\n)+["']?(?:-d(?:\s|[\\`]\r?\n)+(?:[^\s$`]{0,9}(?:\$\((?:[^()\r\n]|\([^()\r\n]*\))*\)|`[^`\r\n]+`)["'\\]{0,2}|(?![\\`]\r?\n)\S+)|[a-z]+)["']?){0,2}(?:\s|[\\`]\r?\n)+["']?text["']?(?:\s|[\\`]\r?\n)+)(?:.*[\\`]\r?\n)*.*""", r'\1[redacted]', log.redact(str(cmd or ''))))   # to the line's end, its continuation lines too: a quoted password may hold ; & |


def shell_short(cmd):
    """Format a shell command into a compact 60-char table cell."""
    lines = re.split(r'\r?\n', str(cmd or '').replace("'\"'\"'", "'").replace("'\\''", "'"))
    for i, s in enumerate(lines):
        for _ in range(9):
            if not _PRE.match(s):
                break
            s = _PRE.sub('', s, count=1)
        if not s.strip():
            continue
        m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", s)
        if m:
            w, end = m[1], len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == w:
                    end = j
                    break
            s = f"{s[:s.index('<<')].strip()} <<{w} (heredoc, {end - i - 1} lines)"
        s = re.sub(r'\s+', ' ', s).strip()
        return s[:59] + '…' if len(s) > 60 else s
    return str(cmd or '').strip()


def shell_dir(cmd):
    """Extract the working directory from leading `cd` or `-Dir`, normalized for Windows."""
    c = str(cmd or '')
    m = re.search(r"(?:^|[\s;&|(])(?:cd|Set-Location|pushd)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", c, re.I) or re.search(r"\s-Dir\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", c, re.I)
    if not m:
        return ''
    d = m[1].strip('"\'')
    if IS_WIN:
        d = re.sub(r'^/([A-Za-z])(?=/|$)', r'\1:', d)
    if re.search(r'[$%`~]', d) or (IS_WIN and not re.match(r'^[A-Za-z]:[\\/]|^\\\\', d)) or not osp.isabs(d):
        return ''
    return d


def agent_cli(p):
    """Return True if a process record is an agent CLI (claude or node running Claude Code)."""
    if not p:
        return False
    n = str(p.get('name') or '')
    return bool(re.match(r'^claude(\.exe)?$', n, re.I) or (re.match(r'^node(\.exe)?$', n, re.I) and
                re.search(r'(?i)claude-code|@anthropic-ai[\\/]claude|[\\/]claude(\.exe|\.js|\.mjs)?(\s|"|$)', str(p.get('cmd') or ''))))   # ref-ok: the agent CLI's own file names


def agent_shells(procs):
    """Return background shells whose parent is an agent CLI, excluding this sweep's own process chain."""
    by_id = {p['pid']: p for p in procs}
    mine, q, i = set(), by_id.get(os.getpid()), 0
    while q and q['pid'] not in mine and i < 64:
        mine.add(q['pid'])
        q, i = by_id.get(q['ppid']), i + 1
    return [p for p in procs if re.match(r'^(bash|sh|zsh|pwsh|powershell)(\.exe)?$', p['name'], re.I) and p['pid'] not in mine and agent_cli(by_id.get(p['ppid']))]   # ref-ok: shell process names


def _claude_call(o, frag):
    """$KitShellCall.claude: the tool_use that ran the shell -> {bg, mon, id} (K104: a Monitor call is a background shell too)."""
    content = (o.get('message') or {}).get('content') or []
    for u in content if isinstance(content, list) else []:
        if isinstance(u, dict) and u.get('type') == 'tool_use' and frag in str((u.get('input') or {}).get('command') or ''):
            mon = str(u.get('name')) == 'Monitor'
            return {'bg': bool((u.get('input') or {}).get('run_in_background')) or mon, 'mon': mon, 'id': str(u.get('id') or ''), 'cmd': str(u['input']['command'])}
    return None


SHELL_CALL = {'claude': {'want': '"tool_use"', 'call': _claude_call}}


def _transcript_root(kind):
    try:
        from _kit import adapters
        return adapters.invoke('transcript', kind, 'root') or {}
    except Exception:
        d = osp.join(osp.expanduser('~'), '.claude', 'projects')
        return {'dir': d, 'filter': '*.jsonl'} if kind == 'claude' else {}


def find_shell_transcripts(want):
    """per new shell (key -> {cmd, created}) the transcript whose tool call ran it, nearest its start."""
    out, frags, seen = {}, {}, {}
    for k, w in want.items():
        fs = sorted(re.findall(r'[^"\\\r\n\t]{8,}', w['cmd']), key=len, reverse=True)
        if fs:
            frags[k] = fs[0][:120]
    if not frags:
        return out
    frm = min(want[k]['created'] for k in frags) - datetime.timedelta(minutes=1)
    from bossy.lib import supervise_stats
    tail = supervise_stats.read_file_tail
    out_path = supervise_stats.find_shell_output_path
    for kind, sc in SHELL_CALL.items():
        r = _transcript_root(kind)
        if not r.get('dir') or not osp.isdir(r['dir']):
            continue
        for f in glob.glob(osp.join(glob.escape(r['dir']), '**', r.get('filter') or '*.jsonl'), recursive=True):
            if datetime.datetime.fromtimestamp(osp.getmtime(f), UTC) < frm:
                continue
            text = tail(f, 16 * 2 ** 20)
            for k, fr in frags.items():
                i = text.find(fr)
                while i >= 0:
                    s0 = text.rfind('\n', 0, i) + 1
                    e = text.find('\n', i)
                    e = len(text) if e < 0 else e
                    line = text[s0:e]
                    i = text.find(fr, e)
                    m = re.search(r'"timestamp":"([^"]+)"', line)
                    if sc['want'] not in line or (m and abs((_dt(m[1]) - want[k]['created']).total_seconds()) > 120):
                        continue
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    u = sc['call'](o, fr)
                    if not u or not o.get('timestamp'):   # no time of its own: a copy of an earlier request (api-request-blob), no call
                        continue
                    gap = abs((_dt(o['timestamp']) - want[k]['created']).total_seconds())
                    if gap <= 120:
                        seen.setdefault(k, set()).add(_norm_path(f))
                    if gap <= 120 and (k not in out or gap < out[k]['gap']):
                        out[k] = {'file': f, 'cmd': u['cmd'], 'at': o.get('timestamp'), 'bg': u['bg'], 'mon': u['mon'], 'gap': gap, 'tuid': u['id'], 'out': out_path(text, u['id']) if kind == 'claude' else ''}
    for k, v in out.items():
        v['shared'] = len(seen.get(k, ())) > 1   # the same command in two transcripts at that moment: owner unproven
    return out


def shell_owner(tx, board):
    """Resolve shell ownership and finished state from coordinator transcript, workflow journal, .meta.json, and board entries."""
    if not tx:
        return {'name': 'unknown', 'finished': False, 'coordinator': False}
    root = _transcript_root('claude').get('dir')
    if root and _norm_path(osp.dirname(tx)) == _norm_path(root):
        return {'name': 'coordinator', 'finished': False, 'coordinator': True}
    es = sorted((b for b in board if b.get('transcript') and _norm_path(b['transcript']) == _norm_path(tx)),
                key=lambda b: (b.get('status') != 'left', _dt(b.get('joined')) or util.now()))   # a row still on the board first: a later one of its transcript that left ended no agent
    e = es[-1] if es else None
    name, fin = (e or {}).get('agent'), (e or {}).get('status') == 'left'
    m = re.search(r'agent-(\w+)\.jsonl$', tx)
    aid = m[1] if m else ''
    j = osp.join(osp.dirname(tx), 'journal.jsonl')
    if osp.isfile(j):
        for lo in jsonio.read_jsonl(j, contains=f'"{aid}"'):
            if lo.get('type') == 'started' and not name:
                name = str(lo.get('label') or '').split(':', 1)[-1].split('@')[0]
            if lo.get('type') == 'result':
                fin = True
    else:
        mt = jsonio.read_json(re.sub(r'\.jsonl$', '.meta.json', tx)) or {}
        name = name or mt.get('agentType')
        fin = fin or bool(mt.get('finished'))
    live = bool((e and e.get('status') != 'left' and util.holder_alive(e) is not False) or (name and _live({'agent': str(name)}) is True))
    from bossy.lib import sessions
    return {'name': str(name) if name else f'agent {aid}', 'finished': bool(fin), 'coordinator': False, 'live': live,
            'session': (e or {}).get('session'), 'last': sessions.last_activity(tx, e or {}, str((e or {}).get('tool') or ''))}


POLL_RX = re.compile(r'(^|[\s;&|(])(until|while|for)\s|\bsleep\s+[-\d]|\bglab api\b|\bgh run watch\b|--watch\b|\bpipes\b|\b(envy|pokey|bossy)\.(ps1|py)\s+(\w+\s+)*wait\b')


def _iso(t):
    return t.astimezone().strftime('%Y-%m-%dT%H:%M:%S')


def _kill_shell(pid, tree):
    """End a shell and the tree found for it ({pid: created}: Git Bash cuts parent links, so by pid) -> the pids that still run."""
    t0 = tree.get(pid)
    mine = {t: c for t, c in tree.items() if (t == pid or c and (not t0 or c >= t0)) and proc.pid_alive(t, c)}   # never an older or a reused pid
    for t in mine:
        if IS_WIN:
            proc.kill_tree(int(t))
        else:
            try:
                os.kill(int(t), 15)
            except OSError:
                pass
    end = time.time() + 3   # param-ok: a killed process is gone within the second
    while (left := [t for t, c in mine.items() if proc.pid_alive(t, c)]) and time.time() < end:
        time.sleep(0.1)
    return left


def _shell_kids(procs, shells):
    """{pid: [child rows]} of the snapshot. Git Bash exec kills a command's Windows parent: an orphan joins the shell whose command holds its arguments."""
    kids = {}
    for p in procs:
        kids.setdefault(p['ppid'], []).append(p)
    alive = {p['pid'] for p in procs}
    sh_cmd = {p['pid']: re.sub(r'\s+', ' ', shell_command(p['cmd'])) for p in shells}
    for q in procs if sh_cmd else []:
        if q['ppid'] in alive or q['pid'] in sh_cmd:
            continue
        tail = re.sub(r'\s+', ' ', re.sub(r'^\s*("[^"]*"|\S+)\s*', '', str(q['cmd'] or ''))).strip()
        if len(tail) < 12:
            continue
        hit = [s for s in shells if tail in sh_cmd[s['pid']]]
        if not hit and re.search(r'(?i)\b(pre-?push|pre-?commit|commit-msg|prepare-commit-msg|post-(checkout|merge|rewrite))\b', tail):   # a git hook's run
            hit = [s for s in shells if re.search(r'\bgit(\.exe)?\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*(push|commit|merge|pull|rebase|checkout|switch|cherry-pick|am)\b', sh_cmd[s['pid']])]
        if len(hit) > 1 and q.get('created'):
            hit = sorted((s for s in hit if s.get('created') and s['created'] <= q['created']), key=lambda s: s['created'])[-1:]
        if len(hit) == 1:
            kids.setdefault(hit[0]['pid'], []).append(q)
    return kids


def _shell_tree(p, kids):
    """{pid: row} of a shell and all below it."""
    tree, st = {}, [p]
    while st:
        q = st.pop()
        if q['pid'] not in tree:
            tree[q['pid']] = q
            st.extend(kids.get(q['pid'], []))
    return tree


def _kill_set(p, kids, procs, tx):
    """{pid: created} of a shell and what is proven below it: no child older than its parent; a cut-off one (_shell_kids goes by its arguments,
    which another owner's process can share) only when its environment names the shell's transcript."""
    import psutil
    seen, out, st = {q['pid'] for q in procs}, {p['pid']: p.get('created')}, [p]
    while st:
        q = st.pop()
        for c in kids.get(q['pid'], []):
            if c['pid'] in out or not (c.get('created') and q.get('created') and c['created'] >= q['created']):
                continue
            if c['ppid'] not in seen:
                try:
                    of = psutil.Process(c['pid']).environ().get('KIT_TRANSCRIPT')
                except (psutil.Error, OSError):
                    of = ''
                if not tx or not of or _norm_path(of) != _norm_path(tx):
                    continue
            out[c['pid']] = c['created']
            st.append(c)
    return out


def shell_sweep(state, now, auto_fix=False, procs=None, sampler=None, gap_seconds=2.0, read_only=False, sample_all=False, kill=None):
    """Audit agent background shells for ORPHAN and STALLED states; -AutoFix reaps safe shells not held in the land queue."""
    procs = sweep_procs() if procs is None else procs
    from bossy.lib import supervise_stats
    sampler = sampler or supervise_stats.proc_sample
    kill = kill or _kill_shell
    grace, stuck_min = _p('idle.graceMinutes'), _p('supervise.shellStuckMinutes')
    old = state.get('shells') if isinstance(state.get('shells'), dict) else {}
    new, rows, flags = {}, [], []
    again = state.get('shellLeft') if isinstance(state.get('shellLeft'), dict) else {}   # {pid: created}: outlived the shell they belong to
    for x, at in list(again.items()) if auto_fix and not read_only else []:
        if kill(int(x), {int(x): _dt(at)}):
            flags.append(flag('WATCH', f'SHELL CHILD pid {x}: ending it failed again', 'End it by hand.', kind='SHELL CHILD', who=f'pid {x}'))
        else:
            again.pop(x)
    gated = {str(t.get('pid')) for t in _json_files(gate_ledger()) if proc.pid_alive(t.get('pid'), t.get('start') or None)}
    board = _json_files(paths.kit_path('board'))
    shells = agent_shells(procs)
    made0 = lambda p: p.get('created') or now
    kids = _shell_kids(procs, shells)
    want = {}
    for p in shells:
        k0 = f"{p['pid']}@{_iso(made0(p))}"
        if not (isinstance(old.get(k0), dict) and 'shared' in old[k0]):
            want[k0] = {'cmd': shell_command(p['cmd']), 'created': made0(p)}
    found = find_shell_transcripts(want) if want else {}   # once per shell: the tool_use line is written before the shell starts
    tail, out_path, out_of = supervise_stats.read_file_tail, supervise_stats.find_shell_output_path, supervise_stats.shell_output
    seen, trees = [], {}
    for p in shells:
        made = made0(p)
        age = _min(now, made)
        key = f"{p['pid']}@{_iso(made)}"
        s = old[key] if isinstance(old.get(key), dict) else {}
        new[key] = s
        if s.get('killed'):
            continue
        cmd = shell_command(p['cmd'])
        f = found.get(key) or {}
        if 'tx' in s:   # stored before the mark was kept: looked up once more; not found = unproven, never killed
            s.setdefault('shared', bool(f.get('shared', True)))
        else:
            s.update(tx=str(f.get('file') or ''), shared=bool(f.get('shared')), bg=bool(f.get('bg')), mon=bool(f.get('mon')), tuid=str(f.get('tuid') or ''), out=str(f.get('out') or ''))
        if s.get('bg') and not s.get('out') and s.get('tuid') and int(s.get('outTries') or 0) < 5:   # its tool_result is written after the shell starts
            s['outTries'] = int(s.get('outTries') or 0) + 1
            s['out'] = out_path(tail(s['tx'], 16 * 2 ** 20), s['tuid'])
        tree = _shell_tree(p, kids)
        cpu = sum(float(q.get('cpu') or 0) for q in tree.values())
        kc = {f"{q['pid']}@{q.get('created')}": float(q.get('cpu') or 0) for q in tree.values() if q is not p}
        flat = p.get('cpu') is not None and s.get('cpu') is not None and abs(cpu - float(s['cpu'])) < 0.02
        moved = 'activeTicks' not in s or (p.get('cpu') is not None and not flat)
        base = s.get('kids') if isinstance(s.get('kids'), dict) else None
        busy = any(str(t) in gated for t in tree) or any(kc[k] - (float(base[k]) if base and k in base else 0) >= 1 for k in kc)
        s.update(cpu=cpu, kids=kc, age=round(age, 1))
        if not s.get('bg') and age < 10:
            continue   # a foreground call, or one moved to the background: listed from 10 min on
        ot = out_of(s.get('out'))
        out_moved = bool(ot) and (ot['bytes'] != int(s.get('outBytes') or 0) or ot['ticks'] != int(s.get('outTicks') or 0))
        if ot:
            s.update(outBytes=ot['bytes'], outTicks=ot['ticks'], last=ot.get('last'))
        seen.append({'p': p, 's': s, 'key': key, 'made': made, 'age': age, 'cmd': cmd, 'tree': tree, 'cpu': cpu, 'busy': busy, 'moved': moved or out_moved, 'ot': ot})
        if sample_all or not (moved or out_moved):
            trees[key] = list(tree)   # the sample pair (and its wait) only for a shell that looks quiet
    delta = supervise_stats.tree_delta(trees, sampler, gap_seconds)
    hb = leases.sweep_minutes()
    land = land_agents()
    keep = held_dirs(board)
    for r in seen:
        p, s, made, age, cmd, tree, busy, ot = r['p'], r['s'], r['made'], r['age'], r['cmd'], r['tree'], r['busy'], r['ot']
        s['listed'] = True
        o = shell_owner('' if s.get('shared') else s.get('tx'), board)   # two transcripts ran this command: whose it is is not proven, no kill
        d = shell_dir(cmd)
        gone = bool(d) and not osp.exists(d)
        dl = delta.get(r['key'])
        act = r['moved'] or (dl and (dl.get('cpu', 0) >= 0.02 or dl.get('io', 0) > 0))
        now_t = now.timestamp()
        if act or not s.get('activeAt'):
            s['activeAt'] = now_t
            s['activeTicks'] = clock.net_ticks(now_t)   # .NET ticks kept for a ps1 reader during the switch
        quiet = max(0.0, (now_t - float(s['activeAt'])) / 60)
        stuck = not act and quiet >= stuck_min and age >= stuck_min
        if not stuck:
            s['stuck'], s['stuckAt'] = 0, None
        elif not s.get('stuckAt') or _min(now, _dt(s['stuckAt'])) * 2 >= hb:
            s['stuck'], s['stuckAt'] = int(s.get('stuck') or 0) + 1, stored(now)
        idle = _min(now, o.get('last')) if o.get('last') else 1e9
        poll = bool(POLL_RX.search(cmd))
        owner_gone = o.get('finished') and not o.get('live') and not busy and idle >= grace
        if not owner_gone:
            s['gone'], s['goneAt'] = 0, None
        elif not s.get('goneAt') or _min(now, _dt(s['goneAt'])) * 2 >= hb:
            s['gone'], s['goneAt'] = int(s.get('gone') or 0) + 1, stored(now)
        why = '; '.join(x for x in (f"owner {o['name']} finished, idle {int(idle)} min" if owner_gone else '', f'dir gone: {d}' if gone else '',
                                    f"no CPU, IO or output for {int(quiet)} min, {s.get('stuck')} sweep(s)" if stuck else '') if x)
        short = f"{'monitor: ' if s.get('mon') else ''}{shell_short(safe_cmd(cmd))}"
        one = re.sub(r'\s+', ' ', safe_cmd(cmd)).strip()
        s['owner'], s['short'] = o['name'], short
        left = []
        may = owner_gone and reap_ok(o, land, p['pid'], made.isoformat(), cmd, keep)
        if may and (s['gone'] >= 2 or (not poll and idle >= 20)) and auto_fix and not read_only:
            mine = _kill_set(p, kids, procs, s.get('tx'))
            left = kill(p['pid'], mine) or []
            if kept := {str(x): stored(mine[x]) for x in left if x != p['pid'] and mine.get(x)}:   # once the shell is gone no sweep has a row for them
                state['shellLeft'] = again = {**again, **kept}
            log.write_log('calls', 'shell-kill', {'pid': p['pid'], 'owner': o['name'], 'why': why, 'dir': d, 'what': f"{'could not end' if left else 'killed'} shell {p['pid']} ({why}): {one[:300]}", **({'left': left} if left else {})})
            if not left:
                s['killed'] = True
                flags.append(flag('INFO', f"auto-fixed: killed shell {p['pid']} of {o['name']} ({why}): {short}", 'Nothing to do.'))
                continue
        sstate = ', '.join(x for x in ('ORPHAN' if owner_gone or gone else '', 'STALLED' if stuck else '') if x) or 'running'
        in_land = str(o.get('name')) in land or (o.get('session') and str(o['session']) in land)
        if left:
            nxt = f"ending it failed, still running: pid {', '.join(map(str, left))}; the server's next sweep tries again"
        elif sstate == 'running':
            nxt = ''
        elif o.get('coordinator'):
            nxt = 'yours: TaskStop it'
        elif owner_gone and in_land:
            nxt = f"{o['name']} holds or waits in the land queue: no kill (its land step may run here)"
        elif owner_gone:
            nxt = "nothing to do: the server's next sweep kills it" if may else 'no kill: it works in a worktree a live agent or a landing holds'
        elif o['name'] == 'unknown':
            nxt = 'its owner is not proven: leave it'
        elif o.get('live') or busy:
            nxt = f"board msg -To {o['name']} -Text '<message>' to end it (live agent or busy tree: no kill)"
        else:
            nxt = f"{o['name']} ends it (TaskStop)"
        rows.append({'pid': p['pid'], 'host': p['ppid'], 'short': short, 'cmd': safe_cmd(cmd), 'owner': o['name'], 'age': round(age), 'state': sstate, 'next': nxt, 'dir': d,
                     'cpu': round(r['cpu'], 1), 'cpuNow': dl.get('pct') if dl else None, 'ioMB': round(dl['ioTotal'] / 2 ** 20, 1) if dl and dl.get('ioTotal') is not None else None,
                     'kids': len(tree) - 1, 'quiet': round(quiet), 'outKB': round(ot['bytes'] / 1024) if ot else None,
                     'outAge': round(max(0.0, _min(now, _dt(ot.get('at'))))) if ot else None, 'last': str(s.get('last') or '')})
        s60 = short[:60]
        if sstate != 'running':
            flags.append(flag('WATCH', f"SHELL {sstate} pid {p['pid']} of {o['name']} ({s60}): {why}", nxt, kind=f'SHELL {sstate}', who=o['name'], age=f'{int(age)} min', problem=f"pid {p['pid']} {s60}: {why}"))
    fin_min = _p('supervise.finishedMinutes')
    cpu_done = {}
    for k, g in old.items():
        if k not in new and isinstance(g, dict) and g.get('tuid') and g.get('cpu') is not None and not g.get('cpuSaved') and not g.get('bg'):   # a background call's result came at its start: no wall to split
            cpu_done[g['tuid']] = [round(float(g['cpu']), 1), round(now.timestamp())]   # its tree's CPU seconds at the last sample: the call's busy time
            g['cpuSaved'] = True
        if k in new or not isinstance(g, dict) or not g.get('listed'):
            continue
        if g.get('ended'):
            if (now.timestamp() - float(g.get('endedAt') or 0)) / 60 < fin_min:
                new[k] = g
            continue
        ot = out_of(g.get('out'))
        if ot:
            g['last'], g['outBytes'] = ot.get('last'), ot['bytes']
        g['ended'], g['endedAt'] = True, now.timestamp()   # where it ended
        new[k] = g
    state['shells'] = new
    if cpu_done and not read_only:   # one record per ended shell; the history pass adds it to the call (session_history.merge_cpu)
        from bossy.lib import session_history as shx
        cf = shx.cpu_file()
        keep = {x: v for x, v in (jsonio.read_json(cf, {}) or {}).items() if isinstance(v, list) and len(v) == 2 and v[1] >= now.timestamp() - 2 * 86400}
        jsonio.write_atomic(cf, json.dumps({**keep, **cpu_done}, separators=(',', ':')))
    return {'rows': rows, 'flags': flags}


def stop_left_shells(entry, procs=None, hits=None, kill=None, board=None, land_state=None):
    """Kill background shells belonging exclusively to a leaving session's transcript and holder process."""
    tx, ses = str(entry.get('transcript') or ''), str(entry.get('session') or '')
    if not tx or not ses:
        return []
    board = _json_files(paths.kit_path('board')) if board is None else board
    others = [b for b in board if str(b.get('session') or '') != ses]
    root = _transcript_root('claude').get('dir')
    if (root and _norm_path(osp.dirname(tx)) == _norm_path(root)) or any(
            b.get('status') != 'left' and b.get('transcript') and _norm_path(b['transcript']) == _norm_path(tx) for b in others):
        return []   # a shared transcript: no shell is provably this session's
    me = {'name': entry.get('agent'), 'session': ses}
    keep = held_dirs(others, land_state)   # land entries' dirs (its own too: a handoff's successor lands there) + live rows' worktrees
    joined, hp = _dt(entry.get('joined')), str(entry.get('holderPid') or '')
    procs = sweep_procs() if procs is None else procs
    kill = kill or _kill_shell
    hp = hp if any(str(q['pid']) == hp and agent_cli(q) for q in procs) else ''   # a holder that is no agent CLI proves nothing
    sh = agent_shells(procs)
    want = {str(p['pid']): {'cmd': shell_command(p['cmd']), 'created': p.get('created') or util.now()} for p in sh}
    if hits is None:
        hits = find_shell_transcripts(want) if want else {}
    out, kids = [], _shell_kids(procs, sh)
    for p in sh:
        h = hits.get(str(p['pid']))
        w = want[str(p['pid'])]
        if not h or not h.get('bg') or h.get('shared') or _norm_path(h['file']) != _norm_path(tx):
            continue
        if hp and str(p.get('ppid')) != hp:
            continue   # another agent process's shell (pid ancestry: its parent is not this row's holder)
        if joined and w['created'] < joined - datetime.timedelta(minutes=1):
            continue   # older than this session's join: another holder's
        if not reap_ok(me, set(), p['pid'], w['created'].isoformat() if p.get('created') else None, w['cmd'], keep):
            continue
        left = kill(p['pid'], _kill_set(p, kids, procs, tx))
        log.write_log('calls', 'shell-kill', {'pid': p['pid'], 'owner': str(entry.get('agent')), 'why': 'its agent left the board', **({'left': left} if left else {})})
        out.append(f"{'could not end' if left else 'killed'} {'monitor' if h.get('mon') else 'shell'} {p['pid']} of {entry.get('agent')}: {shell_short(safe_cmd(want[str(p['pid'])]['cmd']))}")
        if left:   # its callers go on without a word: said here
            print(f"{out[-1]}; still running: pid {', '.join(map(str, left))}, end it by hand")
    return out


def supervise_guard_shells(auto_fix=False, sw=None):
    """Supervise hook: collect shell flags and populate sw.shell_rows."""
    if sw is not None:
        sw.shell_rows = []
    if not _within(sw, 'shells'):
        return None
    try:
        r = shell_sweep(sw.state if sw is not None else {}, util.now(), auto_fix=auto_fix)   # the time of the process list, minutes after the sweep's start
        if sw is not None:
            sw.shell_rows = r['rows']
        return r['flags']
    except Exception as e:
        return [flag('WATCH', f'shell sweep failed: {e}', 'Fix kitlib/bossy/lib/supervise_shells.py shell_sweep.')]


# ---- memory: whose process is it; one over supervise.procMaxGB named to its agent
SERVICE = re.compile(r'(?i)^(javaw?|mysqld|mariadbd|postgres|mongod|redis-server|sqlservr|vmmem\w*|emulator|qemu-system[\w-]*)(\.exe)?$')   # builds, databases, WSL, phone lanes: their own caps and stop verbs
CAPPED = re.compile(r'(?i)^(node|claude)(\.exe)?$')   # V8 caps its own heap (a web build's: 6-8 GB)
SHELL = re.compile(r'(?i)^(bash|sh|zsh|pwsh|powershell)(\.exe)?$')   # ref-ok: shell process names


def _older(up, p):
    return bool(up.get('created') and p.get('created') and up['created'] <= p['created'])


def _chain(pid, by_id):
    """(the process and its live ancestors below the agent CLI, True when that CLI is above them); a parent not proven older than its child
    is a reused pid."""
    out, q = [], by_id.get(pid)
    while q and not agent_cli(q) and len(out) < 64:
        out.append(q)
        up = by_id.get(q['ppid'])
        if up and (up in out or not _older(up, q)):
            return out, False
        q = up
    return out, bool(q)


def _own_text(cl):
    """shell_command without the guard's own output wrapper (guard_basetools _filed_cut): no transcript holds that."""
    text = shell_command(cl)
    a, m = text.find('{ '), re.search(r'\n\} \| tee "[^"]*/inline-', text)
    return text[:a] + text[a + 2:m.start()] if m and 0 <= a < m.start() else text


def _args(p):
    """A program's arguments as they stand: its own -c or -e is no agent shell's."""
    return re.sub(r'^\s*("[^"]*"|\S+)\s*', '', p['cmd']).strip()


def _plain(x):
    return re.sub(r'\s+', ' ', _norm_dir(re.sub(r'\\?["\']', '', x.replace('PYTHONUNBUFFERED=1 ', ''))).replace('\n', ' ; ')).strip()


def _ran(hit, top, below):
    """True when that call ran this process, not only named it: it came first and is the shell's whole command, or (a guess, for a line's name
    only) has the orphan's program and arguments where a command starts."""
    if not hit or not hit.get('at') or not top.get('created') or top['created'] < _dt(hit['at']) - datetime.timedelta(seconds=2):
        return False
    run, args = _plain(hit['cmd']), _plain(_own_text(top['cmd']) if below else _args(top))
    if below:
        return bool(run) and run in args
    prog = re.escape(re.sub(r'(?i)\.exe$', '', top['name']).lower())
    return bool(args and re.search(rf'(?:^|[;&|({{])\s*(?:(?:nohup|time|env|timeout \S+|\w+=[^\s;&|()]*) )*(?:[^\s;&|()]*/)?{prog}[\d.]*(?:\.exe)? {re.escape(args)}(?=$|\s*(?:[;&|)}}]|\d*[<>]))', run))


def _shells_of(top, procs):
    """The live agent shells whose command runs this orphan: Git Bash's timeout, env, nohup and bash -c cut the parent link."""
    return [s for s in agent_shells(procs) if s.get('created') and _ran({'cmd': _own_text(s['cmd']), 'at': s['created'].isoformat()}, top, False)]


def started_by(pids, procs):
    """{pid: the tool call that started it (find_shell_transcripts)}: found by its agent's live shell or, that shell ended, by the top process'
    own arguments."""
    by_id, want = {p['pid']: p for p in procs}, {}
    for pid in pids:
        chain, below = _chain(pid, by_id)
        if chain and (SHELL.match(chain[-1]['name']) or not below):   # below the CLI but no shell: its MCP or language server
            own = [chain[-1]] if below else _shells_of(chain[-1], procs)
            top = own[0] if len(own) == 1 else chain[-1]
            cmd = _own_text(top['cmd']) if len(own) == 1 else _args(top)
            if len(cmd) >= 12 and top.get('created'):
                want[pid] = {'cmd': cmd.replace('PYTHONUNBUFFERED=1 ', '\n'), 'created': top['created']}
    return find_shell_transcripts(want) if want else {}


def _cwd(pid):
    try:
        import psutil
        return psutil.Process(pid).cwd()
    except Exception:   # no psutil, ended, or no access
        return ''


def _marked(pid):
    """True when an agent CLI's shell started it: the CLI's mark stays in the environment where the parent link is cut."""
    try:
        import psutil
        env = psutil.Process(pid).environ()
        return bool(env.get('CLAUDECODE')) or ('MSYSTEM' in env and 'HOME' not in env)   # Git Bash hands its own programs a cut environment: in doubt
    except Exception:   # no psutil, ended, or no access
        return False


RUNS_SCRIPT = re.compile(r'(?i)^(pythonw?[\d.]*|py|node|deno|bun|bash|sh|zsh|pwsh|powershell)(\.exe)?$')   # ref-ok: interpreter names
FIRST_ARG = re.compile(r"""(?:(?:-[XW]|(?i:-ExecutionPolicy))\s+\S+\s+|-(?:[uIBEOqvb]+|(?i:NoProfile|NoLogo|NonInteractive|File))\s+)*("[^"]*"|'[^']*'|[^\s"']+)(?=\s|$)""")


def own_script(p):
    """The name of the script file a process runs, '' when its first argument is none. No other argument is looked at: a secret may look like a script."""
    m = FIRST_ARG.match(_args(p)) if RUNS_SCRIPT.match(p['name']) else None
    m = re.fullmatch(r"""(?i)["']?(?:[a-z]:)?(?:[^:]*[\\/])?([^\\/:\s]+\.(?:py|[cm]?js|ts|sh|ps1))["']?""", m[1]) if m else None
    return m[1] if m else ''


def _snap(pid):
    """[the process, then its ancestors] as they stand now, rows as sweep_procs' plus cwd: a short-lived one is gone by the full look."""
    out = []
    try:
        import psutil
        q = psutil.Process(pid)
        while q and len(out) < 8:
            row = {'pid': q.pid, 'ppid': 0, 'name': '', 'cmd': '', 'created': None, 'cwd': ''}
            out.append(row)
            for key, read in (('name', q.name), ('cmd', lambda: ' '.join(f'"{a}"' if ' ' in a else a for a in q.cmdline())), ('cwd', q.cwd),
                              ('created', lambda: datetime.datetime.fromtimestamp(q.create_time(), UTC)), ('ppid', q.ppid),
                              ('tx', lambda: q.environ().get('KIT_TRANSCRIPT', ''))):
                try:
                    row[key] = read()
                except Exception:   # ended meanwhile, or no access: that field stays empty
                    pass
            q = q.parent()
    except Exception:   # no psutil, ended, or no access
        pass
    return out


def _roots():
    """The folders this workspace's agents work in (workspace, repos, worktrees), as _norm_dir writes them, each ending in /."""
    from _kit import config
    c = config.conf(paths.main_clone())
    return {_norm_dir(osp.abspath(r)).rstrip('/') + '/' for r in [c.workspace, c.repos_root, *c.worktree_roots, c.claude_project_dir] if r}


def _places():
    """Folders that prove no owner: every session's agents work in the temp folders too."""
    import tempfile
    return {_norm_dir(osp.realpath(tempfile.gettempdir())).rstrip('/') + '/', '/tmp/', '/var/tmp/'}   # arch-ok: matches other programs' temp paths, writes none


def _script_path(p):
    """own_script's file when its argument is an absolute path, else ''."""
    a = FIRST_ARG.match(_args(p))[1].strip('"\'') if own_script(p) else ''
    return a if re.match(r'(?i)^(?:[a-z]:)?[\\/]', a) else ''


def _outside(chain, own, clis, tx=''):
    """True when a working folder or a script path is known and every one of them, each command line, the agent CLIs above and the
    process's transcript are outside the workspace and its worktrees; a CLI whose folder is not known, or a temp folder, proves nothing."""
    roots, rows = _roots(), [*chain, *own, *clis]
    from _kit import config
    ours = _norm_dir(config.conf(paths.main_clone()).claude_project_dir)
    if ours and re.match(re.escape(ours) + '[-/]', _norm_dir(tx)):   # a session opened in a sub-folder: <dir>-<sub-folder>
        return False
    if any(r in _norm_dir(t) + '/' for t in [*(p['cmd'] for p in rows), tx] for r in roots):
        return False
    homes = [p.get('cwd') or _cwd(p['pid']) for p in clis]
    if not all(homes):
        return False
    seen = [*homes, *(p.get('cwd') or _cwd(p['pid']) for p in (chain[0], *own)), *map(_script_path, chain)]
    seen = [_norm_dir(x).rstrip('/') + '/' for x in seen if x]
    return bool(seen) and not any(x.startswith(r) for x in seen for r in roots | _places())


AGAIN_SEC = 86400   # one wake a day for a script name no one can be named for


def name_big(big, limit_gb, procs=None, hits=None, send=None):
    """One line per agent (its proven processes and those in doubt apart) on big [(pid, name, private bytes, start)], to it and the
    coordinator; each process once (cache/mem-named.json). No agent's process, or one proven outside the workspace: no line. One no agent
    can be named for wakes once a day per script name (key 0@<name>), then only counts. Program, script, folder and parent of each go
    to the calls log, no other argument (it may hold a secret). Ends nothing."""
    f = osp.join(paths.kit_path('cache', create=True), 'mem-named.json')
    was = jsonio.read_json(f, {}) or {}
    big = sorted((b for b in big if f'{b[0]}@{b[3]}' not in was and not SERVICE.match(b[1]) and not CAPPED.match(b[1])), key=lambda b: -b[2])
    if not big:
        return []
    snaps = {b[0]: _snap(b[0]) for b in big}   # first: the full look takes long enough for one to end
    procs = sweep_procs(fresh=True) if procs is None else procs
    have = {p['pid'] for p in procs}
    procs = procs + list({r['pid']: r for rows in snaps.values() for r in rows if r['pid'] not in have}.values())
    hits = started_by([b[0] for b in big], procs) if hits is None else hits
    by_id, board, of = {p['pid']: p for p in procs}, _json_files(paths.kit_path('board')), {}
    one = sum(util.holder_alive(r) is not False for r in _json_files(paths.kit_path('live-sessions'))) < 2   # two windows: whose it is is not known
    work = re.compile(re.escape(_norm_dir(paths.kit_path('agents'))) + r'/([\w.-]+)')
    again = []
    for pid, name, size, _ in big:
        chain, below = _chain(pid, by_id)
        if not chain:
            continue
        hit, folder = hits.get(pid), work.search(_norm_dir(' '.join([*(p['cmd'] for p in chain), chain[0].get('cwd') or _cwd(pid)])))
        own = [] if below else _shells_of(chain[-1], procs)
        ran = _ran(hit, own[0] if len(own) == 1 else chain[-1], below or len(own) == 1)
        if ran and not hit.get('shared'):
            o = shell_owner(hit['file'], board)
            who, sure = o['name'], below and bool(one if o['coordinator'] else o.get('live'))   # one that left ends nothing
        elif folder:   # its shell ended: the work folder it runs from
            who, sure = folder[1], False
        elif not ran and _outside(chain, own, [by_id[s['ppid']] for s in ([chain[-1]] if below else own) if s['ppid'] in by_id],
                                  next((r.get('tx') or '' for r in snaps[pid][:1]), '')):   # another session's or the owner's own
            continue
        elif ran or own or (below and SHELL.match(chain[-1]['name'])) or (not below and _marked(pid)):   # a path in a variable, a loop, code from stdin: no text to search for
            who, sure = '', False
        else:
            continue
        if snaps[pid]:
            me, up = ({**r, 'script': _script_path(r) or own_script(r)} for r in [*snaps[pid], {'name': '', 'cmd': '', 'cwd': ''}][:2])
            log.write_log('calls', 'mem-big', {'pid': pid, 'program': me['name'], 'script': me['script'], 'cwd': me['cwd'], 'ppid': me['ppid'],
                                               'parent': up['name'], 'parentScript': up['script'], 'parentCwd': up['cwd']})
        by_prog = sorted(reversed(chain), key=lambda p: bool(SHELL.match(p['name'])))   # the top program first, its shells last
        what = next(filter(None, map(own_script, by_prog)), 'arguments not shown')   # they, and the call, may hold a secret
        row = (pid, f"{name} pid {pid} holds {size / 2 ** 30:.1f} GB ({what})")
        if not who and what != 'arguments not shown':
            at, n = was.get(f'0@{what}') or (0, 0)
            if time.time() - at < AGAIN_SEC:
                was[f'0@{what}'] = (at, n + 1)
                again.append(f"MEMORY again, owner not proven: {row[1]}, {n + 1} times since {time.strftime('%H:%M', time.localtime(at))}; nobody ends it")
                continue
            was[f'0@{what}'] = (time.time(), 1)
        of.setdefault((who, bool(who and sure)), []).append(row)
    from bossy.lib import supervise_report
    send, lines = send or supervise_report.send_board_msg, []
    for line in again:   # a report rings nobody
        send('supervise', 'coordinator', line, 'report', 'supervise.procMaxGB')
    for (who, sure), rows in of.items():
        more = f"; also over it: pid {', '.join(str(r[0]) for r in rows[1:])}" if rows[1:] else ''
        lines.append(f"MEMORY of {who or 'an agent not known'}: {rows[0][1]}, limit {limit_gb:g} GB (supervise.procMaxGB){more}. "
                     + ('Its agent ends it now: TaskStop its shell, or kill the pid it started ($!); refused: board msg -To coordinator -Kind blocked' if sure else 'Owner not proven or gone: the coordinator checks whose it is, nobody ends it before'))
        for to in dict.fromkeys([who or 'coordinator', 'coordinator']):
            send('supervise', to, lines[-1], 'rule', 'supervise.procMaxGB')
    keep = {k: v for k, v in was.items() if (time.time() - v[0] < AGAIN_SEC if k.startswith('0@') else int(k.split('@')[0]) in by_id)}
    jsonio.write_atomic(f, json.dumps({**keep, **{f'{b[0]}@{b[3]}': 1 for b in big}}))
    return lines + again
