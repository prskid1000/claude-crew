"""board + release: live agent heartbeat tracking and single-writer worktree locking.
Rows: <runtime>/board/<session>.json. Actions: join, beat, show|list, check, leave, msg, inbox, help.
Usage: bossy.py board <action> [flags] · bossy.py release -Agent <id>[,<id>] [-Reason] (bossy SKILL.md).
Exit codes: 0 ok · 1 problem (warnings on beat, other writer, refused leave, failed release) · 2 usage · 3 beat: unknown session.
Sections: L21 helpers · L343 check · L552 verbs"""
import json, os, re, sys, time, uuid
import os.path as osp
from typing import Literal

from _kit import cli, config, jsonio, paths, proc
from bossy.lib import hooks, sessions, util

US = 'bossy.lib.usage'                    # area supervise: lib/usage.py
OUT = 'bossy.lib.outcomes'                # area supervise: lib/outcomes.py
SR = 'bossy.lib.supervise_resources'      # area supervise
REP = 'crafty.lib.supervise_report'       # area crafty: inbox, msg, transcripts, caller session
TI = 'crafty.lib.task_items'              # area crafty: naming, agent ids
MSG_KINDS = ('note', 'hold', 'dispute', 'rule', 'rollback', 'report', 'pause')   # $script:KitMsgKinds (lib/supervise_resources.py)


# ---- helpers: rows, claims, warnings
def _n(t):
    return util.need(t)


def _age(e, at=None):
    """Minutes since the row's beat (no beat: very old)."""
    m = util.minutes_since((e or {}).get('beat'), at)
    return 1e9 if m is None else m


def _hm(v):
    return util.hhmm(v)


def board_dir():
    return paths.kit_path('board', create=True)


def rows():
    return util.read_json_files(board_dir())


def active(stale=None):
    stale = util.fparam('idle.beatMinutes') if stale is None else stale
    return [e for e in rows() if e.get('status') != 'left' and _age(e) < stale]


def norm(p):
    """A path claim: full path, lowercased, no trailing slash; a plain claim (phone, port) only lowercased."""
    if not p:
        return ''
    p = str(p)
    if re.search(r'[\\/]|^[A-Za-z]:', p):
        return osp.normpath(osp.abspath(p)).rstrip('\\/').lower()
    return p.lower()


def _claims(x):
    return [c for c in (norm(w) for w in config.split_list(x or [])) if c]


def item_keys(s):
    """'86abc F2, X1' -> ['86abc f2', '86abc x1']."""
    task, out = None, []
    for t in [t for t in re.split(r'\s*,\s*', str(s or '')) if t]:
        m = re.match(r'^(?P<task>\S+)\s+(?P<check>.+)$', t)
        if m:
            task = m.group('task')
            out.append(t.lower())
        elif task and re.fullmatch(r'[A-Za-z]{0,3}\d+[a-z]?', t):
            out.append(f'{task} {t}'.lower())
        else:
            out.append(t.lower())
    return out


def warnings(me, act):
    """Collect active board conflict/duplicate-area/worktree warning lines for joining session."""
    out = []
    for o in [o for o in act if o.get('session') != me.get('session')]:
        same = o.get('agent') == me.get('agent') and (not me.get('run') or o.get('run') == me.get('run'))
        quiet = _age(o) >= 3 and not (o.get('pid') and proc.pid_alive(o['pid'], o.get('pidStart')))   # join's takeover rule
        if same and quiet:
            out.append(f"STALE: {o['agent']} in session {o.get('session')} is quiet since {_hm(o.get('beat'))}: not a duplicate, continue")
        elif same:
            out.append(f"DUPLICATE: agent {o['agent']} is also active in session {o.get('session')} (joined {_hm(o.get('joined'))}). The newer session must stop without writing.")
        mine = _claims(me.get('worktrees'))
        shared = [c for c in _claims(o.get('worktrees')) if c in mine]
        if shared:
            out.append(f"CLAIM: {o.get('agent')} also claims {', '.join(shared)} (worktree / phone / port). Don't both use it - tell the coordinator.")
        if me.get('run') and o.get('run') == me.get('run') and me.get('items') and o.get('items'):
            theirs = item_keys(o['items'])
            common = [k for k in item_keys(me['items']) if k in theirs]
            if common:
                out.append(f"AREA: {o.get('agent')} also lists {', '.join(common)}.")
    return out


def _print(act):
    util.emit(_n(f'{US}:show_board_rows')(act))


def _set(path, **kv):
    def ch(x):
        x.update(kv)
        return x
    return util.update_entry(path, ch)


def set_crashed():
    """Mark board rows whose holder processes disappeared (crash/reboot) as left + crashed, returning affected rows."""
    out = []
    for e in rows():
        if e.get('status') != 'left' and util.holder_alive(e) is False:
            _set(e['_file'], status='left', crashed=paths.kit_stamp())
            out.append(e)
    return out


def _live(row):
    """Check board row liveness via _kit.leases.live (or holder PID heuristic)."""
    fn = util._core('leases', 'live')
    return fn({'session': row.get('session')}) if fn else util.holder_alive(row) is not False


# ---- join
def area_overlap(typ, run, area, live):
    """Kitties run in parallel on disjoint kit areas (-Area: files / folders): a WATCH per live kitty of another run naming the same path or a parent."""
    def parts(s):
        return {p.strip('/').removesuffix('/**').removesuffix('/*').lower() for p in re.split(r'[\s,]+', str(s or '').replace('\\', '/')) if p.strip('/')}
    mine = parts(area)
    out = []
    for e in live if typ == 'kitty' and mine else []:
        hit = sorted(m for m in mine for o in parts(e.get('area')) if e.get('type') == 'kitty' and str(e.get('run') or '') != run
                     and (m == o or m.startswith(o + '/') or o.startswith(m + '/')))
        if hit:
            out.append(f"WATCH area overlap with {e.get('agent')} ({', '.join(hit)}): bossy.py board msg {e.get('agent')} to split the files before editing")
    return out


def _join(a, d, stale):
    agent, typ, run, area = a['agent'], a['type'], a['run'], a['area']
    if not (agent or typ):
        print('usage: bossy.py board join -Type <role> [-Run] [-Subject <words>] [-Area] [-Items] [-Claims] (-Agent <id>: legacy)')
        return 2
    notes, every = [], rows()
    if typ == 'kitty' and area:
        notes += area_overlap(typ, run, area, [e for e in every if e.get('type') == 'kitty' and e.get('status') != 'left' and _age(e, util.now()) < stale and util.holder_alive(e) is not False])
    auto = bool(typ) and typ != 'coordinator' and agent in ('', typ)   # one coordinator per session: its role is its name
    if auto:   # a legacy row (area id or <type>-<run>) keeps its id
        old = sorted([e for e in every if run and area and e.get('type') == typ and e.get('run') == run and e.get('area') == area
                      and (str(e.get('agent', '')).lower().startswith(typ.lower() + '-') or e.get('agent') in (area, f'{typ}-{run}'))],
                     key=lambda e: util.parse_at(e.get('joined')) or util.now())
        agent = old[-1]['agent'] if old else _n(f'{TI}:new_agent_id')(typ, f'{typ}-{run}' if run else '', area, a['items'], a['subject'])
        notes.append(f'RUN-ID: you are {agent} (checkpoint, inbox: -Agent {agent})')
    if auto and run:
        try:
            _n(f'{TI}:naming')(['check', 'run', run])
        except Exception as e:
            notes.append(re.sub(r'^kitbag\.py naming check run \S+: ', '', str(e)))
    agent = agent or typ
    mn = _n(f'{US}:model_note')()
    notes += [mn] if isinstance(mn, str) and mn else list(mn or [])
    pushed = osp.splitext(_n(f'{REP}:inbox_file')(agent))[0] + '.pushed'
    if osp.exists(pushed):
        os.remove(pushed)
    now = util.now()
    mine = sorted(set(_claims(a['worktrees'])))
    same = [e for e in every if e.get('agent') == agent and str(e.get('run') or '') == run and e.get('status') != 'left']
    # no claims, no -Session: two spawns of one id -> PARALLEL
    rj = [e for e in same if not a['resume'] and (mine or (a['session'] and e.get('session') == a['session'])) and _age(e, now) < 2
          and '|'.join(sorted(set(_claims(e.get('worktrees'))))) == '|'.join(mine)]
    rejoin = max(rj, key=lambda e: util.parse_at(e.get('joined')) or now) if rj else None

    def fresh_tx(e):
        t = e.get('transcript')
        return bool(t) and osp.exists(t) and (now.timestamp() - osp.getmtime(t)) / 60 < stale / 6
    peer = [e for e in same if not (a['resume'] or rejoin) and util.holder_alive(e) and (_age(e, now) < stale or fresh_tx(e))]
    other = [e for e in every if not auto and not a['resume'] and run and e.get('run') and (not a['session'] or e.get('session') != a['session'])
             and typ != 'coordinator' and e.get('agent') == agent and str(e.get('run')) != run and e.get('status') != 'left'
             and util.holder_alive(e) and _age(e, now) < stale]   # one id in two live runs shares leases (retro)
    if other:
        print(f"REFUSED: agent id {agent} is live in run {other[0]['run']}: give this agent another id")
        return 2
    if peer:
        b = agent
        if auto:
            agent = _n(f'{TI}:new_agent_id')(typ)
        else:
            n, ids = 2, {e.get('agent') for e in active(stale)}
            while f'{b}-{n}' in ids:
                n += 1
            agent = f'{b}-{n}'
        same = []
        notes.append(f"PARALLEL: {b} runs in session {peer[0].get('session')}: you are {agent}")
    if rejoin:
        tok, joined = rejoin['session'], rejoin.get('joined')
        notes.append(f'REJOIN: same agent, run and claims within 2 min - reusing session {tok}')
    else:
        tok, joined = re.sub(r'[\\/:*?"<>|\s]', '-', agent) + '-' + uuid.uuid4().hex[:8], paths.kit_stamp('stored', now)
    for o in [o for o in same if o.get('session') != tok]:   # the dead pid is the join shell's: not alone
        alive = o.get('pid') and proc.pid_alive(o['pid'], o.get('pidStart'))
        age = _age(o, now)
        shared = [c for c in _claims(o.get('worktrees')) if c in mine]
        hl = util.holder_alive(o)   # one session's agents share its process: a live holder loses its row only to -Resume
        why = (f"its session process {o.get('holderPid')} is gone (crash or restart)" if hl is False
               else f'no heartbeat for {int(age)} min' if not alive and age >= 3 and hl is None
               else ('-Resume' + (f" on {', '.join(shared)}" if shared else '')) if a['resume'] and (shared or not mine) else None)
        if not why:
            if age >= 3:
                notes.append(f"QUIET: session {o.get('session')} of a live session process, last beat {_hm(o.get('beat'))}: kept (a crashed one: join -Resume)")
            continue
        try:
            _set(o['_file'], status='left', takenOverBy=tok, takenOverAt=paths.kit_stamp('stored', now))
            notes.append(f"TAKEOVER: replaced session {o.get('session')} ({why}; joined {_hm(o.get('joined'))}, last beat {_hm(o.get('beat'))})")
        except Exception as e:
            notes.append(f"could not take over session {o.get('session')}: {e}")
    me = dict(agent=agent, type=typ or os.environ.get('CLAUDE_AGENT_TYPE', ''), session=tok, run=run, subject=a['subject'], area=area,
              items=','.join(a['items']), worktrees=config.split_list(a['worktrees']), contracts=a['contracts'], status='working',
              joined=joined, beat=paths.kit_stamp('stored', now), pid=os.getpid(), pidStart=proc.pid_start(os.getpid()), **(proc.holder() or {}))
    bg = _n(f'{US}:budget')(tool=a['tool'], model=a['model'], role=me['type']) or {}
    me.update(tool=bg.get('tool'), model=bg.get('model'), budget=bg.get('budget'), handoff=bg.get('handoff'), capBy=bg.get('capBy'), spend=None)
    mf = osp.join(d, f'{tok}.json')
    with jsonio.locked(mf):
        jsonio.write_state(mf, me)
    lin, heir = _n(f'{US}:run_lineage'), _n(f'{US}:area_heir')
    hos = [h for h in (_n(f'{US}:handoffs')(1e6, tok) or [])
           if (h.get('agent') == agent and str(h.get('run') or '') == run) or (str(h.get('run') or '') != run and lin(h, me)) or heir(h, me)]
    if hos:
        ho = max(hos, key=lambda h: util.parse_at(h.get('beat')) or now)
        _set(ho['_file'], continuedBy=tok)
        print(f"CONTINUE: the previous {ho.get('agent')} ({ho.get('run')}) handed off at its budget: read its resume brief {ho.get('handoffBrief')} first")
    ck = util.checkpoint(agent, run)
    if isinstance(ck, dict) and not ck.get('done') and ck.get('next') != 'none' and (not run or not ck.get('run') or ck.get('run') == run):
        rb, cf = util.resume_brief_file(agent, run), paths.checkpoint_file(agent, run)
        print(f"CHECKPOINT: start at step '{ck.get('next')}': {f'{rb} (bossy.py resume verified it), ' if osp.exists(rb) else ''}{re.sub(r'json$', 'md', cf)}."
              ' Done steps: verify (sha, MR, doc exist), never redo; an uncommitted diff is the interrupted step\'s work: keep it')
    print(f'SESSION {tok}   (pass -Session {tok} to beat / check / leave)')
    act = [e for e in active(stale) if e.get('session') != tok]
    near = [e for e in act if (run and str(e.get('run') or '') == run) or any(c in mine for c in _claims(e.get('worktrees')))]
    far = [e for e in act if e not in near]
    if typ == 'coordinator' or not far:
        _print(act)
    else:
        _print(near) if near else print('board: nobody else in your run')
        groups = {}
        for e in far:
            k = str(e.get('run') or '')
            groups[k] = groups.get(k, 0) + 1
        print(f"  other runs: {' · '.join(f'{k or '(no run)'} {v}' for k, v in sorted(groups.items()))} (rows: board show [-Run <run>])")
    util.emit(notes)
    w = warnings(me, act)
    if w:
        print('WARNINGS:')
        util.emit([f'  {x}' for x in w])
    c = a['contracts'] or next((e.get('contracts') for e in active(stale) if e.get('run') == run and e.get('contracts')), '')
    if c and osp.exists(c):   # a pointer, not a dump
        with open(c, encoding='utf-8', errors='replace') as fh:
            nl = len(fh.read().splitlines())
        print(f'CONTRACTS: {c} ({nl} lines): Read it if your task uses it, and again before every push')
    print(f"budget: {bg.get('tool')} {bg.get('model') or '(default model)'} {bg.get('budget')} tokens, handoff at {bg.get('handoff')} ({bg.get('capBy')}),"
          f" never earlier; instructions cap {bg.get('instrCap')}; design window {bg.get('design')} (no stop)")
    if bg.get('mismatch'):
        print(bg['mismatch'])
    return 0


# ---- beat
def _beat(a, d, stale):
    s = a['session'] or _n(f'{REP}:find_caller_session')('board beat')
    f = osp.join(d, f'{s}.json')
    if not s or not osp.exists(f):
        print(f"board beat: unknown session '{s or ''}': board join first, then beat with the SESSION it prints")
        return 3
    got = {}

    def ch(x):   # a beat proves it lives: a reaped row is back, no crash mark
        if x.get('status') == 'left' and x.get('takenOverBy'):
            got['taken'] = x
            return None
        x['beat'] = paths.kit_stamp()
        if a['status']:
            x['status'] = a['status']
        elif x.get('status') == 'left' and not x.get('handoffBrief'):
            x['status'] = 'working'
        if x.get('crashed') and x.get('status') != 'left':
            x['crashed'] = None
        got['me'] = x
        return x
    util.update_entry(f, ch)
    if got.get('taken'):
        t = got['taken']
        print(f"TAKEN OVER: session {t.get('takenOverBy')} replaced {s} at {_hm(t.get('takenOverAt'))}. Stop without writing and tell the coordinator.")
        return 1
    me, ho = got.get('me') or {}, None
    from _kit import adapters, os_, status
    rt = adapters.invoke('transcript', status.transcript_kind(me['tool']), 'root') if me.get('tool') else None
    tf = me.get('transcript')
    if not tf and rt and not (me.get('txTry') and util.minutes_since(me['txTry']) < util.fparam('supervise.transcriptRetryMinutes', None)):
        _set(f, txTry=paths.kit_stamp())
        tf = _n(f'{REP}:find_transcript')(f'(pass -Session {s} to beat', rt.get('filter'), rt.get('dir'))
    sp = os_.spend(tf) if tf else None
    if tf and not sp and not me.get('transcript'):
        _set(f, transcript=tf)
    if sp:
        budget = _n(f'{US}:budget')
        bg = budget(model=sp['model'], role=me.get('type')) if sp.get('model') and sp['model'] != me.get('model') else \
            {k: me.get(k) for k in ('budget', 'handoff', 'model', 'capBy')}
        _set(f, transcript=tf, spend=sp.get('spend'), model=bg.get('model'), budget=bg.get('budget'), handoff=bg.get('handoff'), capBy=bg.get('capBy'))
        print(f"budget: spend {sp.get('spend')} / {f'{bg.get('handoff')} ({bg.get('capBy')})' if bg.get('handoff') else bg.get('budget')}")
        if bg.get('handoff') and sp.get('spend', 0) >= bg['handoff']:
            ho = sessions.handoff_line(me, s, f"spend {sp.get('spend')} >= {bg['handoff']}")
        else:   # Claude Code: its hook asked first (one record)
            util.emit(_n(f'{US}:ctx_check_line')(tf, sp.get('spend'), (budget(model=bg.get('model'), role=me.get('type')) or {}).get('design')))
    if not ho and tf:
        ih = sessions.instr_handoff(me, s, tf, f'{f}.cx')
        if str(ih or '').startswith('HANDOFF'):
            ho = ih
        else:
            util.emit(ih)
    if not ho:   # past budget.stepHours: a fresh agent from the checkpoint
        ho = sessions.step_age_handoff(me, s)
    util.emit(ho)
    try:
        _n('bossy.lib.storage:storage_tick')()
    except Exception:
        pass
    for m in _n(f'{REP}:read_inbox_new')(me.get('agent')) or []:
        print(f'MESSAGE (follow it; a rule holds for the rest of your run): {m}')
    pz = util.active_pause(me.get('run') or '')
    if pz:
        util.emit(_n(f'{SR}:pause_line')(pz.get('reason'), s))
    w = warnings(me, active(stale))
    if w:
        print('WARNINGS:')
        util.emit([f'  {x}' for x in w])
        if any(not x.startswith('STALE:') for x in w):
            return 1
    return 0


# ---- check: a worktree's one writer, or a CONTEXT-CHECK answer
def _check(a, d, stale):
    if a['decision']:
        if not a['ctx'] or not a['reason']:
            print('usage: board check -Decision continue|handoff -Reason <why> -Ctx <key> [-Session <token>]')
            return 2
        cr = _n(f'{US}:set_ctx_check')(a['ctx'], a['decision'], a['reason'], osp.join(d, f"{a['session']}.json") if a['session'] else '')
        util.emit(cr)
        return 1 if str(cr or '').startswith('board check: no ') else 0
    if not a['worktree']:
        print('usage: board check -Worktree <dir> -Session <token>')
        return 2
    mine = norm(a['worktree'])
    others = [e for e in active(stale) if e.get('session') != a['session'] and mine in _claims(e.get('worktrees'))]
    if others:
        util.emit([f"OTHER WRITER: {e.get('agent')} (session {e.get('session')}, status {e.get('status')}, beat {_hm(e.get('beat'))})" for e in others])
        return 1
    if a['session']:   # claimed: cleanup keeps it
        def ch(x):
            if mine not in _claims(x.get('worktrees')):
                x['worktrees'] = config.split_list(x.get('worktrees') or []) + [a['worktree']]
            return x
        util.update_entry(osp.join(d, f"{a['session']}.json"), ch)
    print('ok: no other active agent claims this worktree')
    return 0


# ---- leave
def _leave_stopped(a, every):
    """-Status stopped: the coordinator stopped a workflow: its rows close; leases and checkpoints stay for resume."""
    run = a['run']
    if not run or a['session'] or (a['status'] == 'parked' and not a['agent']):
        print('usage: board leave -Run <run> -Status stopped (every open row of a workflow you stopped) | '
              '-Run <run> -Agent <row or step> -Status stopped|parked [-Reason <why>] (one row: closed, or shown PAUSED)')
        return 2
    if a['agent']:
        return _leave_row(a, every)
    gone =[e for e in every if e.get('status') != 'left' and e.get('run') == run and str(e.get('type') or '') != 'coordinator']
    if not util.active_pause(run) and not a['force'] and (not gone or any(util.holder_alive(e) is not False for e in gone)):
        print(f'refused: no pause covers run {run} (its agents may still work); pause it first, or -Force for a workflow you stopped')
        return 1
    for e in gone:
        _set(e['_file'], status='left', stopped=paths.kit_stamp(), closedBy='workflow stopped')
    print(f"left (workflow stopped): {len(gone)} row(s) of run {run}{': ' + ', '.join(e.get('agent', '') for e in gone) if gone else ''}; resume starts them at their last checkpoint")
    return 0


def mark_steps(run, name, mark, launches):
    """Write mark on the open workflow steps of run named name (label or its item) into their launch records -> the labels."""
    from _kit import status
    out = []
    for l in launches:
        j = osp.join(str(l.get('wfDir') or ''), 'journal.jsonl')
        if l.get('run') != run or l.get('completed') or not osp.isfile(j):
            continue
        ev = [x for x in (jsonio.loads_or_text(ln) for ln in jsonio.read_text(j).splitlines()) if isinstance(x, dict)]
        hit = {str(s.get('label')): str(s.get('agentId') or '') for s in status._open_steps(ev)   # unmarked: a stopped step can be parked
               if name.lower() in (str(s.get('label')).lower(), status.label_names(s.get('label'))[0].lower())}

        def ch(x):
            x['stepMarks'] = {**(x.get('stepMarks') or {}), **{k: {**mark, 'agentId': i} for k, i in hit.items()}}
            return x
        if hit and util.update_entry(l['_file'], ch):
            out += sorted(hit)
    return out


def _leave_row(a, every):
    """-Run <run> -Agent <row> -Status stopped | parked: the coordinator closes or parks one row: the agent's board row, else an
    open workflow step (no board row; supervise shows it from the journal). Leases and checkpoints stay for a resume."""
    run, name, park = a['run'], a['agent'], a['status'] == 'parked'
    why, at = a['reason'] or f"{'parked' if park else 'stopped'} by the coordinator", paths.kit_stamp()
    mine = [e for e in every if e.get('status') != 'left' and e.get('run') == run and e.get('agent') == name]
    if not a['force'] and any(_age(e) < util.fparam('idle.beatMinutes') for e in mine):
        print(f'refused: {name} ({run}) still beats; -Force for a row you stopped')
        return 1
    for e in mine:
        _set(e['_file'], status='left', closedBy=why, **({'paused': at, 'beat': at} if park else {'stopped': at}))
    steps = mark_steps(run, name, {'state': 'paused' if park else 'stopped', 'at': at, 'why': why}, util.read_json_files(paths.kit_path('launches')))
    if not mine and not steps:
        print(f'no open board row or workflow step {name} in run {run}')
        return 1
    print(f"{'parked (shown PAUSED)' if park else 'left (stopped)'}: {', '.join([e.get('agent', '') for e in mine] + steps)} of run {run}: {why}")
    return 0


def _leave(a, d, stale):
    every = rows()
    if a['status'] in ('stopped', 'parked'):
        return _leave_stopped(a, every)
    s, agent, run = a['session'], a['agent'], a['run']
    mine = [e for e in every if e.get('agent') == agent and e.get('status') != 'left' and (not run or e.get('run') == run)] if not s and agent else []
    if mine and not a['force']:   # token lost: the agent's newest live row
        s = sorted(mine, key=lambda e: (util.holder_alive(e) is not False, str(e.get('beat') or '')), reverse=True)[0]['session']
    elif a['force'] and not s:   # else a gone / quiet one
        act = {e.get('session') for e in active(stale)}
        g = [e for e in mine if util.holder_alive(e) is False or e.get('session') not in act]
        s = g[0]['session'] if g else ''
    elif not s and not agent:
        s = _n(f'{REP}:find_caller_session')()
    f = osp.join(d, f'{s}.json')
    if not s or not osp.exists(f):
        lm = _n(f'{OUT}:leave_miss')(s, agent, run, a['force'], every, stale)
        util.emit(lm.get('text'))
        return int(lm.get('code') or 0)
    paused, handoff = a['status'] == 'paused', a['handoff']
    if not a['force'] and not paused:
        ck = _n(f'{OUT}:leave_check')(f)
        if ck:
            util.emit(ck)
            return 1
    left = {}

    def ch(x):
        x['status'], x['beat'] = 'left', paths.kit_stamp()
        if handoff:
            x['handoffBrief'] = handoff
        if paused:
            x['paused'] = x['beat']
        left.update(x)
        return x
    util.update_entry(f, ch)
    la, lr = left.get('agent', ''), str(left.get('run') or '')
    cf = paths.checkpoint_file(la, lr)
    if not paused:   # a handoff: the estimate was too low
        try:
            from _kit import params
            params.add_spend_obs(left, 'short' if handoff else 'ok')
        except NotImplementedError:
            pass
    if not paused and not handoff and osp.exists(cf):   # next join starts fresh
        try:
            with jsonio.locked(cf):
                c = jsonio.read_json(cf)
                if isinstance(c, dict) and (not c.get('run') or str(c['run']) == lr):
                    c['done'] = True
                    jsonio.write_atomic(cf, json.dumps(c, indent=2, ensure_ascii=False))
        except Exception:
            pass
    twin = [e for e in every if e.get('agent') == la and e.get('session') != s and e.get('status') != 'left' and _live(e)]
    by_holder = sorted({p['agent'] for p in util.read_json_files(paths.kit_path('phones'))   # its phone leases under another id (test:T1hm, holder T1)
                        if p.get('agent') and p['agent'] != la and str(p.get('holder') or '') == la and p.get('holderPid')
                        and str(p['holderPid']) == str(left.get('holderPid') or '')})
    if not paused and not handoff and not twin:   # paused / handed off: successor keeps them
        util.emit(_n(f'{SR}:release_agent')([la] + by_holder, f'left the board ({s})', s))
    if not paused:   # shells, queued wt leases die with it
        try:
            _n(f'{SR}:stop_left_shells')(left)
        except Exception:
            pass
        if not twin:
            _n('crafty.lib.wt_pool:remove_pool_waits')(la)
    if paused:   # poll-ok: local pause record, bounded by -Wait minutes
        until = time.time() + a['wait'] * 60
        pz = util.active_pause(lr)
        while pz and time.time() < until:
            time.sleep(10)
            pz = util.active_pause(lr)
        if pz:
            # still paused: a pause, never a stop (kitty-faults-10: the STOP wording made paused agents drop their run)
            print(f'paused ({s}): the pause still holds; end your turn with status paused, your checkpoint is kept; the coordinator\'s '
                  f'KIT RESUME brings you back (board join -Agent {la} -Run \'{lr}\' -Resume)')
        else:
            print(f"KIT RESUME from the coordinator: board join -Agent {la} -Run '{lr}' -Resume, then go on at your checkpoint's next step")
        return 0
    print(f"left ({s}){f': handoff brief {handoff} (a fresh agent continues: board join prints CONTINUE)' if handoff else ''}")
    return 0


# ---- msg / inbox
def _msg(a, d, stale):
    agent, to, text, kind = a['agent'], a['to'], a['text'], a['kind']
    sf = osp.join(d, f"{a['session']}.json")
    if not agent:   # sender: -Session, else env
        agent = (jsonio.read_json(sf) or {}).get('agent', '') if a['session'] and osp.exists(sf) else (os.environ.get('KIT_AGENT') or os.environ.get('CLAUDE_AGENT', ''))
    if not (agent and to and text):
        print(f"usage: board msg -Agent <me> | -Session <token> -To <id> -Text '<message>' [-Kind {'|'.join(MSG_KINDS)}] [-Ref <id>]")
        return 2
    to = _n(f'{TI}:resolve_agent_alias')(to)
    if kind not in MSG_KINDS:
        print(f"board msg: -Kind '{kind}' unknown ({', '.join(MSG_KINDS)})")
        return 2
    if len(text) > 2000:
        print('board msg: text over 2000 chars: a file, -Ref it')
        return 2
    act = active(stale)
    ids = [e.get('agent') for e in act if e.get('type') == to]
    if ids and to not in ids:
        print(f"board msg: {to} is a type: to {', '.join(ids)}")
        return 2
    r = _n(f'{REP}:send_board_msg')(agent, to, text, kind, a['ref'])
    to = r if isinstance(r, str) and r else to   # $script:KitMsgTo: the resolved target
    held = any(e.get('agent') == to for e in act)
    print(f"sent to {to}{'' if held else ' (not on the board now: it reads it when it joins)'}")
    return 0


def _inbox(a):
    if not a['agent']:
        print('usage: board inbox -Agent <me> [-All]')
        return 2
    if not osp.exists(_n(f'{REP}:inbox_file')(a['agent'])):
        print('inbox: empty')
        return 0
    show = list(_n(f'{REP}:read_inbox_new')(a['agent'], all_=a['all']) or [])
    util.emit(show or 'inbox: nothing unread')
    return 0


# ---- verbs: bossy.py board <action> · bossy.py release
@cli.aliases(worktrees=['claims'])
def board(action: Literal['join', 'beat', 'show', 'list', 'check', 'leave', 'msg', 'inbox', 'help'] = 'show', *, agent='', area='', items: list = None,
          worktrees: list = None, run='', contracts='', session='', status='', worktree='', resume=False, type_='', to='', text='', all_=False,
          model='', tool='', handoff='', wait: float = 1.5, force=False, kind='note', ref='', decision: Literal['', 'continue', 'handoff'] = '',
          reason='', ctx='', subject=''):
    """Manage agent coordination board entries, heartbeats, messages, and conflict checks."""
    if action == 'help':
        util.emit(['  board join|beat|check|leave|show|msg|inbox -Agent -Run [-Subject <words>: the run label] [-Claims] [-Session] [-Tool] [-Kind] [-Ref]   agent board, messages;',
                   '    check -Decision continue|handoff -Reason <why> -Ctx <key>: answers a CONTEXT-CHECK (board beat, the Claude Code hook)'])
        return 0
    d, stale = board_dir(), util.fparam('idle.beatMinutes')
    a = dict(agent=agent, area=area, items=list(items or []), worktrees=list(worktrees or []), run=run, contracts=contracts, session=session,
             status=status, worktree=worktree, resume=resume, type=type_, to=to, text=text, all=all_, model=model, tool=tool, handoff=handoff,
             wait=wait, force=force, kind=kind, ref=ref, decision=decision, reason=reason, ctx=ctx, subject=subject)
    if action == 'join':
        return _join(a, d, stale)
    if action == 'beat':
        return _beat(a, d, stale)
    if action in ('show', 'list'):
        act = [e for e in active(stale) if not run or e.get('run') == run]
        _print(act)
        util.emit([f'  ! {w}' for w in sorted({w for e in act for w in warnings(e, act)})])
        util.emit(hooks.run('board_lines'))   # QA seats, local-env leases
        return 0
    if action == 'check':
        return _check(a, d, stale)
    if action == 'leave':
        return _leave(a, d, stale)
    if action == 'msg':
        return _msg(a, d, stale)
    return _inbox(a)


def release(agent: list = None, reason='agent finished'):
    """Release all active leases held by named agent(s); returns exit code 1 if any release fails."""
    ids = config.split_list(agent or [])
    if not ids:
        cli.stop('usage: bossy.py release -Agent <id>[,<id>] [-Reason <why>]')
    out = list(_n(f'{SR}:release_agent')(ids, reason) or [])
    util.emit(out)
    return 1 if any(re.search(r': FAILED ', str(x)) for x in out) else 0
