"""ctx_hook.py: the PostToolUse hook (settings.json, Claude Code): the context self-check of every agent, workflow agent and the
coordinator (owner 2026-11-23; port of ctx_hook.py). At budget.reviewAt x budget.window tokens, then every budget.reviewEvery, it adds
one CONTEXT-CHECK line to the agent's context; the agent decides continue or a fresh agent and records it (bossy.py board check
-Decision). Matches `_kit.usage` context check format. Also drives the event queue: a joined agent's unread board msgs
(inbox_lines) and, while a pause covers it, the KIT PAUSE line (pause_line), and notes saved since the agent started (notes.inject_live).
Runs after every tool call: stdlib + _kit.notes (one index read), the settings layers only once a check is due.
Usage: python -X utf8 <kit>/kitlib/bossy/ctx_hook.py < hook input. Exit codes: 0 always (a check never blocks a call).
Sections: L17-64 context · L67-177 events · L180-265 main
"""
import json, os, re, sys, time
import os.path as osp

HERE = osp.dirname(osp.abspath(__file__))
KIT = osp.dirname(osp.dirname(HERE))


# ---- context: helpers, a transcript and its last call's context
def _json(f):
    try:
        with open(f, encoding='utf-8-sig') as h:
            return json.load(h)
    except (OSError, ValueError):
        return None


def transcript_of(j):
    """A subagent's own transcript (the hook input names the session's): <session>/subagents[/workflows/<wf>]/agent-<id>.jsonl."""
    tp = str(j.get('transcript_path') or '')
    if not tp or not j.get('agent_id'):
        return tp
    sub, name = osp.join(re.sub(r'(?i)\.jsonl$', '', tp), 'subagents'), f"agent-{j['agent_id']}.jsonl"
    if osp.exists(osp.join(sub, name)):
        return osp.join(sub, name)
    try:
        for w in os.listdir(osp.join(sub, 'workflows')):
            f = osp.join(sub, 'workflows', w, name)
            if osp.exists(f):
                return f
    except OSError:
        pass
    return ''   # never the parent's context for a subagent


def _chunk(file, tail):
    with open(file, 'rb') as h:
        size = os.fstat(h.fileno()).st_size
        n = min(size, 512 * 1024)
        h.seek(size - n if tail else 0)
        return h.read(n).decode('utf-8', 'replace')


def context_of(file):
    """The last model call's context (input + cache write + cache read + output), from the transcript's tail."""
    for line in reversed(_chunk(file, True).split('\n')):
        if '"usage"' not in line:
            continue
        try:
            u = (json.loads(line).get('message') or {}).get('usage')
        except (ValueError, AttributeError):
            continue
        if not u:
            continue
        return sum(int(u.get(k) or 0) for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens'))
    return 0


# ---- events: the board row, its unread msgs, the KIT PAUSE line
def _ms(at):
    """Date.parse: ISO text -> epoch ms (no zone = local), None when not a date."""
    import datetime
    try:
        d = datetime.datetime.fromisoformat(str(at).replace('Z', '+00:00'))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return (d - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)) // datetime.timedelta(milliseconds=1)


def row_of(tf, board):
    """The live board row of the SESSION line board join printed into the transcript's first 512 KB."""
    row = None
    for m in re.finditer(r'SESSION ([\w.-]+) {3}\(pass -Session \1 to beat', _chunk(tf, False)):
        r = _json(osp.join(board, f'{m.group(1)}.json'))
        if isinstance(r, dict) and r.get('agent') and r.get('status') != 'left' and (
                not r.get('transcript') or osp.abspath(r['transcript']).lower() == osp.abspath(tf).lower()):
            row = r   # a row bound to another transcript: a quoted line
    return row


def pause_line(row, d):
    """KIT PAUSE (AGENTS.md "Pause"): every tool call of a live row an open pause covers (_kit.leases.pause_covers)."""
    try:
        ps = [p for p in (_json(osp.join(d, f)) for f in os.listdir(d) if f.endswith('.json')) if isinstance(p, dict) and p.get('state') != 'resumed']
    except OSError:
        ps = []
    run = str(row.get('run') or '')
    kr = bool(re.match(r'^(kitty|learny|tidy|kit)-', run))

    def covers(p):
        if run in (p.get('released') or []):
            return False
        if any(isinstance(a, dict) and a.get('agent') == row.get('agent') and (not a.get('run') or a.get('run') == run) for a in p.get('agents') or []):
            return True
        if p.get('run') == '*':
            return not (p.get('kind') == 'product' and kr) and not (p.get('kind') == 'kit' and not kr)
        return bool(run) and p.get('run') == run
    hit = sorted((p for p in ps if covers(p)), key=lambda p: _ms(p.get('at')) or 0)
    if not hit:
        return ''
    p = hit[-1]
    line = p.get('line') or ('KIT PAUSE from the coordinator (bossy.py pause: ' + (p.get('reason') or 'pause') +
                             '): now: checkpoint, wt commit (WIP, no push), release your leases, then board leave -Session {session} -Status paused')
    return str(line).replace('{session}', str(row.get('session')))


def _key(m):
    """Compute inbox cursor fingerprint (`epoch_ms|from|fnv1a_utf16`) for deduplication."""
    h = 0x811c9dc5
    b = str(m.get('text')).encode('utf-16-le', 'surrogatepass')
    for i in range(0, len(b), 2):
        h = ((h ^ (b[i] | b[i + 1] << 8)) * 0x01000193) & 0xffffffff
    return f"{_ms(m.get('at'))}|{m.get('from')}|{h:08x}"


def _take_lock(lock):
    if osp.dirname(HERE) not in sys.path:
        sys.path.insert(0, osp.dirname(HERE))
    from _kit.locks import try_lock   # only on the rare paths (unread msgs, a due check): the hook stays stdlib-light
    fd = try_lock(lock, stale=10)   # param-ok: stale-lock bound
    if fd is None:
        return False
    os.close(fd)
    return True


def inbox_lines(row, board):
    """Collect and pop unread board inbox notification lines for agent row."""
    name = re.sub(r'[^\w.-]', '_', str(row.get('agent')).lower())
    f, pf = osp.join(board, 'inbox', f'{name}.jsonl'), osp.join(board, 'inbox', f'{name}.pushed')
    if not osp.exists(f):
        return []
    unread = []
    with open(f, encoding='utf-8', errors='replace') as h:
        for line in h:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if isinstance(m, dict) and not m.get('read') and _ms(m.get('at')) is not None:
                unread.append(m)
    if not unread:
        return []
    lock = pf + '.lock'
    if not _take_lock(lock):
        return []
    try:
        seen = set()
        if osp.exists(pf):
            with open(pf, encoding='utf-8') as h:
                seen = set(h.read().splitlines())
        fresh = [m for m in unread if _key(m) not in seen]
        if not fresh:
            return []
        with open(pf, 'a', encoding='utf-8', newline='\n') as h:
            h.write(''.join(f'{_key(m)}\n' for m in fresh))

        def hm(at):
            return time.strftime('%H:%M', time.localtime(_ms(at) / 1000))
        return [f"MESSAGE for {row.get('agent')} (board inbox; follow it; a rule holds for the rest of your run): {hm(m.get('at'))} from {m.get('from')}"
                f"{' [' + str(m['kind']) + ']' if m.get('kind') and m.get('kind') != 'note' else ''}: {m.get('text')}{' (ref ' + str(m['ref']) + ')' if m.get('ref') else ''}"
                for m in fresh if m.get('kind') != 'pause']
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass


# ---- main: inbox lines, the KIT PAUSE line, then the context check
def _cfg_at(o, path):
    for k in path.split('.'):
        o = o.get(k) if isinstance(o, dict) else None
    return o


def check(j, out):
    """Evaluate prompt-cache age and context-budget thresholds from transcript/checkpoint into out hook lines."""
    tf = transcript_of(j)
    if not tf or not osp.exists(tf):
        return
    sys.path[1:1] = [osp.dirname(HERE), osp.join(osp.dirname(HERE), 'crafty')]   # skills/ (_kit), skills/crafty (kit_config)
    from _kit import paths
    ex = _json(osp.join(KIT, 'kitlib', 'crafty', 'kit.example.json')) or {}
    pm, rt = paths.MAP, paths.runtime_dir(KIT)
    try:
        board = osp.join(rt, pm['runtime']['board'])
        row = row_of(tf, board)
        if row:
            out += inbox_lines(row, board)
            pl = pause_line(row, osp.join(KIT, pm['stateDir'], pm['durable']['pauses']))
            if pl:
                out.append(pl)
    except Exception:
        pass
    try:   # notes saved after this agent started (_kit.notes.inject_live)
        from _kit.steps import step_on
        if j.get('session_id') and step_on('steps.notes.liveInject'):
            from _kit import notes
            out += [x for x in [notes.inject_live(f"{j['session_id']}-{j.get('agent_id') or 'main'}", str(j.get('agent_type') or ''), KIT)] if x]
    except Exception:
        pass
    ctx = context_of(tf)
    if not ctx:
        return
    from kit_config import kit_config, kit_param   # only once a check may be due
    win = float(_cfg_at(kit_config(KIT), 'budget.window') or _cfg_at(ex, 'budget.window') or 0)
    win = min(win, float(os.environ.get('KIT_LOCAL_CTX') or win))   # a local model: its served context
    first, every = int(kit_param(KIT, 'budget.reviewAt') * win + 0.5), kit_param(KIT, 'budget.reviewEvery')
    if first <= 0 or every <= 0 or ctx < first:
        return
    th = first + every * ((ctx - first) // every)
    key = re.sub(r'(?i)\.jsonl?$', '', osp.basename(tf))
    cache = osp.join(rt, pm['runtime']['cache'], 'ctx-checks')
    cf = osp.join(cache, re.sub(r'[^\w.-]', '_', key) + '.json')
    os.makedirs(cache, exist_ok=True)
    lock = cf + '.lock'
    if not _take_lock(lock):   # parallel tool calls: one hook asks
        return
    ask = False
    try:
        rec = _json(cf) or {}
        if float(rec.get('asked') or 0) < th:
            ask = True
            rec.update(transcript=tf, asked=th, askedAt=time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime()))
            with open(cf, 'w', encoding='utf-8') as h:
                h.write(json.dumps(rec, separators=(',', ':'), ensure_ascii=False))
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass
    if not ask:
        return
    orch = osp.join(HERE, 'bossy.py').replace('\\', '/')
    k = lambda n: f'{int(n / 1000 + 0.5)}k'
    out.append(f"CONTEXT-CHECK: context {k(ctx)} (self-check at {k(th)}, next at {k(th + every)}): decide now: continue when the rest of this "
               f"phase fits (reads in ranges, no new phase), else hand off at the phase end (crafty.py checkpoint -Brief, board leave -Handoff, "
               f"a fresh agent); record it: python -X utf8 '{orch}' board check -Decision continue|handoff -Reason '<why>' -Ctx {key}")


def main():
    """Hook entrypoint inspecting context/cache thresholds and delivering pending board inbox lines."""
    out = []
    try:
        check(json.loads(sys.stdin.buffer.read().decode('utf-8')), out)
    except Exception:
        pass
    if out:
        sys.stdout.write(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': '\n'.join(out)}}, ensure_ascii=False, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
