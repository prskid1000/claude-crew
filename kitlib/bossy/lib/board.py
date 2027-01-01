"""board + release: live agent heartbeat tracking and single-writer worktree locking.
Rows: <runtime>/board/<session>.json. Actions: join, beat, show|list, check, leave, msg, inbox, help.
Usage: bossy.py board <action> [flags] · bossy.py release -Agent <id>[,<id>] [-Reason] [-Force] (bossy SKILL.md).
Exit codes: 0 ok · 1 problem (warnings on beat, other writer, REFUSED join / leave, failed release) · 2 usage · 3 beat not run:
unknown session.
Sections: L18-652 helpers · L655-907 check · L910-987 verbs · L990-1114 handoffs"""
import contextlib, datetime, glob, json, os, re, time, uuid
import os.path as osp
from typing import Literal

from _kit import cli, clock, config, jsonio, leases, locks, log, paths, proc, status, wip, work
from bossy.lib import hooks, sessions, util
from bossy.lib.util import fparam, parse_at, read_json_files

MSG_KINDS = ('note', 'question', 'blocked', 'red', 'landed', 'handoff', 'progress', 'hold', 'dispute', 'rule', 'rollback', 'report', 'pause')   # $script:KitMsgKinds (lib/supervise_resources.py)


# ---- helpers: rows, claims, warnings
def _age(e, at=None):
    """Minutes since the row's beat (no beat: very old)."""
    return util.minutes_since((e or {}).get('beat'), at, 1e9)


def _hm(v):
    return util.hhmm(v)


def board_dir():
    return paths.kit_path('board', create=True)


def rows():
    return util.read_json_files(board_dir())


def active(stale=None):
    """Rows not left that beat within stale minutes, or whose session lives and whose transcript moves (_tx_moved): long work beats seldom."""
    stale = util.fparam('idle.beatMinutes') if stale is None else stale
    every = util.read_json_files(board_dir(), '*.json', max(24, (stale + 1) / 60))   # a row not written for a day is not opened
    return [e for e in every if e.get('status') != 'left' and (_age(e) < stale or util.holder_alive(e) is not False and _tx_moved(e, every))]


def send_to(agent, transcript='', rows_=None):
    """The coordinator's relay to a board agent: 'SendMessage <transcript agent id> (<board id>)'; one session's agents share a harness
    name, so a relay by name reached the wrong one (learny-5 p5). A workflow agent (SendMessage by id resumes a second copy): a board
    msg by its board id; no transcript: SendMessage by name. transcript: the flagged row's own (two rows of one id never mix)."""
    row = max((e for e in (rows() if rows_ is None else rows_) if e.get('agent') == agent and (not transcript or str(e.get('transcript')) == str(transcript))),
              key=lambda e: (e.get('status') != 'left', bool(e.get('transcript')), str(e.get('joined') or '')), default={})
    transcript = transcript or (str(row.get('transcript') or '') if row.get('status') != 'left' else '')
    if transcript and (status.tail_cached('claude', str(transcript)) or {}).get('killed'):   # 12-24: a relayed WAKE line revived a stopped tester, two ran the same checks
        return f'NOT NOW ({agent}: stopped on purpose, a message would start it again)'
    from bossy.lib import crash_gate
    if why := crash_gate.ask_first(agent, row.get('run') or (crash_gate.NO_RUN if row else '')):   # a message by id resumes an agent that has ended
        return f'NOT NOW ({agent}: {why})'
    m = re.search(r'agent-(a[0-9a-f]{12,})\.jsonl$', str(transcript))
    if m and re.search(r'[\\/]workflows[\\/]', str(transcript)):
        return f'bossy.py board msg -To {agent} -Kind note -Text'
    return f'SendMessage {m.group(1)} ({agent})' if m else f'SendMessage {agent}'


def norm(p):
    """A path claim: full path, lowercased, no trailing slash; a plain claim (phone, port) only lowercased."""
    if not p:
        return ''
    return full(p).lower()


def full(p):
    """A path claim as its full path ('.' too: a row is read from other folders); a plain claim as it is."""
    p = str(p)
    return osp.normpath(osp.abspath(p)).rstrip('\\/') if re.search(r'[\\/]|^[A-Za-z]:|^\.\.?$', p) else p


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
        quiet = _age(o) >= util.fparam('board.quietMinutes') and not (o.get('pid') and proc.pid_alive(o['pid'], o.get('pidStart')))   # join's takeover rule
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
    from bossy.lib import budget
    util.emit(budget.show_board_rows(act))


def _same_tx(e, tx):
    """The row's transcript is `tx` ('' / none = no)."""
    from bossy import ctx_hook
    t = e.get('transcript')
    return bool(t and tx) and ctx_hook.stem(t) == ctx_hook.stem(tx)


def _set(path, **kv):
    def ch(x):
        x.update(kv)
        return x
    return util.update_entry(path, ch)


def bind(tok, tx):
    """Store that session tok is the last board join of transcript tx (ctx_hook.row_of). After the row: a cut between them leaves the agent not replaced."""
    from bossy import ctx_hook
    f = ctx_hook.pointer(tx, board_dir())
    os.makedirs(osp.dirname(f), exist_ok=True)
    jsonio.write_state(f, {'session': tok})


def _bind_late(e, tx):
    """A beat's row whose join did not store its transcript: the call (tx) and the join's own output in it both name it."""
    from bossy import ctx_hook
    from bossy.lib import supervise_report
    s, at = e.get('session'), e.get('transcript')
    if not s or at and ctx_hook.stem(at) != ctx_hook.stem(tx) or (jsonio.read_json(ctx_hook.pointer(tx, board_dir())) or {}).get('session') == s:
        return at
    if (ctx_hook.row_of(tx, board_dir()) or e).get('session') != s or s not in supervise_report.transcript_sessions(tx):
        return at
    _set(osp.join(board_dir(), f'{s}.json'), transcript=tx)
    bind(s, tx)
    return tx


def _was_running(at):
    """Did a session that runs now already run at this time (a stamp of time.time); not known: yes."""
    known = [util.parse_at(s.get('holderStart')) for s in util.read_json_files(paths.kit_path('live-sessions')) if util.holder_alive(s) is not False]
    return not known or any(t is None or t.timestamp() <= at for t in (*known, util.parse_at(proc.holder().get('holderStart')) or known[0]))


def _rejoined(e, every=None):
    """A later row shares this row's transcript: this one is superseded (one that left hides no row still open)."""
    t = str(e.get('transcript') or '')
    return bool(t) and any(o.get('transcript') == t and o.get('session') != e.get('session') and (o.get('status') != 'left' or e.get('status') == 'left')
                           and str(o.get('joined') or '') > str(e.get('joined') or '')
                           for o in (rows() if every is None else every))


def _tx_moved(e, every=None):
    """The row's transcript mtime when written within idle.beatMinutes (its agent lives on, e.g. resumed in a new session process), else 0;
    0 too when a later row shares the transcript (_rejoined), or when every session that runs now started after that
    write: nobody is left who could go on with it, so it was cut, however short ago."""
    t = str(e.get('transcript') or '')
    if not t or _rejoined(e, every):
        return 0.0
    mt = osp.getmtime(t) if osp.isfile(t) else 0.0
    return mt if time.time() - mt < util.fparam('idle.beatMinutes') * 60 and _was_running(mt) else 0.0


def _tx_holder(e):
    """{holderPid, holderStart} of the session that runs now and owns the row's transcript, {} = not known: a revived row names it before its first beat."""
    parts = re.sub(r'(?i)\.jsonl$', '', str(e.get('transcript') or '')).replace('\\', '/').split('/')
    return next(({k: s.get(k) for k in ('holderPid', 'holderStart')} for s in util.read_json_files(paths.kit_path('live-sessions'))
                 if s.get('session') in parts and s.get('holderPid') and util.holder_alive(s) is True), {})


def holder_gone(e, every=None):
    """A live row whose session process is gone and whose transcript is quiet: crashed (every route that marks one asks this)."""
    return e.get('status') != 'left' and util.holder_alive(e) is False and not _tx_moved(e, every)


def set_crashed():
    """Mark board rows whose holder processes disappeared (crash/reboot) as left + crashed, returning affected rows; a row marked
    whose transcript moved since, or marked for a gone session process that runs after all, works again (2026-12-11: resumed agents ran up to 1.7 h on rows marked crashed)."""
    out, every = [], rows()
    for e in every:
        if holder_gone(e, every):
            at = paths.kit_stamp()
            if _set_if_still(e, status='left', crashed=at, holderGone=at):
                out.append(e)
        elif e.get('crashed') and e.get('status') == 'left' and not any(e.get(k) for k in ('takenOverBy', 'handoffBrief', 'paused', 'stopped', 'finished')) \
                and (_tx_moved(e, every) > (util.parse_at(e['crashed']) or util.now()).timestamp()
                     or e.get('holderGone') == e['crashed'] and e.get('holderStart') and util.holder_alive(e) is True and not _rejoined(e, every)):   # only a mark that said the process is gone (a quiet or forced one stays his to answer); no start: a reused pid
            _set_if_still(e, status='working', crashed=None, resumedAt=paths.kit_stamp(), **_tx_holder(e))
    return out


def _set_if_still(e, **kv):
    """_set, only on a row no one wrote a sign or an end to since `e` was read -> written."""
    done = []

    def ch(x):
        if all(x.get(k) == e.get(k) for k in ('beat', 'status', 'session')):
            x.update(kv)
            done.append(True)
        return x
    util.update_entry(e['_file'], ch)
    return bool(done)


def _live(row):
    """Check board row liveness via _kit.leases.live."""
    return leases.live({'session': row.get('session')})


# ---- join
def area_overlap(typ, run, area, live):
    """Kitties run in parallel on disjoint kit areas (-Area: files / folders): a WATCH on the live kitties of another run naming the same path or a parent, in one line."""
    def parts(s):
        return {p.strip('/').removesuffix('/**').removesuffix('/*').lower() for p in re.split(r'[\s,]+', str(s or '').replace('\\', '/')) if p.strip('/')}
    mine = parts(area)
    out = []
    for e in live if typ == 'kitty' and mine else []:
        hit = sorted(m for m in mine for o in parts(e.get('area')) if e.get('type') == 'kitty' and str(e.get('run') or '') != run
                     and (m == o or m.startswith(o + '/') or o.startswith(m + '/')))
        if hit:
            out.append(f"{e.get('agent')} ({', '.join(hit)})")
    return [f"WATCH area overlap with {' · '.join(out)}: bossy.py board msg -To <agent> -Text '<files>' to split the files before editing"] if out else []


def _scope(tx):
    """What a tester's prompt says it tests -> (the first env or target it names, its task ids); ('', set()) unknown."""
    from _kit import adapters, tracker
    from envy.lib import config as envs
    from pokey.lib import targets
    text = adapters.invoke('transcript', 'claude', 'first', {'file': tx}) or ''
    names = list(envs.env_names())
    with contextlib.suppress(RuntimeError):   # no targets file
        names += (targets.pokey_targets()['data'].get('targets') or {})
    env = re.search(rf"(?i)(?<![\w-])(?:{'|'.join(map(re.escape, sorted(names, key=len, reverse=True)))})(?![\w-])", text) if names else None
    one = r'(?=[a-z]*\d)(?=\d*[a-z])[a-z\d]{5,}\b'
    ids = {i for m in re.finditer(rf'(?i)(?:\btasks?\b|/t/)[\s:#(]*((?:{one}(?:\s*(?:,|&|\+|\band\b)\s*)*)+)', text) for i in util.item_tasks(m[1])}
    if rx := tracker.task_tag_rx().replace('(?<id>', '(?P<id>'):
        ids |= {m.groupdict().get('id') or '' for m in re.finditer(rx, text)} - {''}
    return env[0].lower() if env else '', {i.lower() for i in ids}


def _twins(tx, typ, run, items, every):
    """The open testers of another run whose prompt names this one's env and a task of it -> [(row, tail, env, tasks)]. With -Items only those
    with a check of these; a workflow's tester asks nobody."""
    if typ not in ('checky', 'test') or not tx or re.search(r'[\\/]workflows[\\/]', tx):
        return []
    mine, out = None, []
    for e in every:
        t = str(e.get('transcript') or '')
        if e.get('type') not in ('checky', 'test') or e.get('status') == 'left' or not t or norm(t) == norm(tx) or (run and str(e.get('run') or '') == run) or holder_gone(e, every):
            continue
        if items and not set(item_keys(','.join(items))) & set(item_keys(e.get('items'))):
            continue
        mine = mine or _scope(tx)
        env, ids = _scope(t)
        if env and env == mine[0] and ids & mine[1]:
            out.append((e, status.tail_cached('claude', t) or {}, env, sorted(ids & mine[1])))
    return out


def _continue(hos, tok):
    """Name the newest handoff's resume brief to the session that takes it over, and mark it taken -> its row, {} for none."""
    ho = {}
    if hos:
        ho = max(hos, key=lambda h: util.parse_at(h.get('beat')) or util.now())
        from bossy.lib import units
        got = units.adopt(ho, tok)   # first: a cut here leaves the handoff open
        _set(ho['_file'], continuedBy=tok)
        me = work.row(tok)
        own = (ho.get('agent'), str(ho.get('run') or '')) == (me.get('agent'), str(me.get('run') or ''))   # its own unit, even when the take failed
        work.end(ho, done=not own and str(ho.get('unit') or '').split('#')[0] != str(me.get('unit') or '').split('#')[0])   # its work goes on in this agent's unit: the old one holds no worktree
        print(f"CONTINUE: the previous {ho.get('agent')} ({ho.get('run')}) handed off at its budget: read its resume brief {ho.get('handoffBrief')} first")
        util.emit(got)
    return ho


def _join_waits(me, hos, every):
    """Why a join with no reserved key (me: its row to be), or a claim of a worktree (me: only its type), must wait: it would go on with cut work, or with a
    handoff whose session died, and the owner has not said yes; '' = go on. New work and an agent that lives never wait. A gate that fails holds what was begun,
    never the coordinator or new work: somebody must join to repair it."""
    key = lambda e: (e.get('agent'), str(e.get('run') or ''))
    mine = [e for e in every if me.get('agent') and key(e) == key(me)]
    live = [e for e in mine if e.get('status') != 'left' and util.holder_alive(e) is not False]
    who = [*([me] if me.get('agent') and not live else []), *hos]
    if me.get('type') == 'coordinator' or not who:
        return ''
    try:
        from bossy.lib import crash_gate
        set_crashed()   # cut a moment ago: asked too
        return crash_gate.join_waits(who)
    except Exception as e:   # noqa: BLE001 (a gate that cannot answer never says yes)
        why = f'crash gate failed ({type(e).__name__}: {e}): start nothing, look at bossy.py start -List'
    try:
        begun = mine or hos or any(((r.get('last') or {}).get('name'), str(r.get('run') or '')) == key(me) for r in work.open_units(skip_lost=True))
    except Exception as e:   # noqa: BLE001 (nobody can say that it is new)
        return f'{why}; work records not read ({type(e).__name__}: {e})'
    return why if begun else ''


def _heirs(me):
    """The open handoffs a session with this row goes on with."""
    same = lambda h: h.get('agent') == me['agent'] and str(h.get('run') or '') == me['run']
    return [h for h in handoffs(1e6, me['session']) or [] if same(h) or (str(h.get('run') or '') != me['run'] and run_lineage(h, me)) or area_heir(h, me) or worktree_heir(h, me)]


def _refused(code, text):
    """A refused verb: printed, and its reason in the call log (cli.run)."""
    log.CALL['why'] = text
    print(text)
    return code


def _join(a, d, stale):
    with locks.locked(osp.join(d, 'join')):   # one join at a time picks its id: parallel spawns of one run saw no peer, all took kitty-78 (learny-5)
        status.sweep_memo()   # its checks read the whole board about nine times: a file is parsed again only when it changed
        try:
            return _join_locked(a, d, stale)
        finally:
            status.end_sweep_memo()


def _join_locked(a, d, stale):
    from bossy.lib import units
    if a['unit']:
        try:
            r0 = units.open_for(a['unit'])
        except (KeyError, ValueError, work.Lost) as e:
            return _refused(1, f'REFUSED board join: {e.args[0]}')
        a.update(agent=a['agent'] or (r0.get('last') or {}).get('name') or '', type=r0.get('type') or a['type'], run=r0.get('run') or a['run'], area=r0.get('area') or '',
                 subject=r0.get('subject') or a['subject'], items=config.split_list(r0.get('items') or []), resume=True)
    agent, typ, run, area = a['agent'], a['type'], a['run'], a['area']
    if not (agent or typ):
        return _refused(2, 'usage: bossy.py board join -Unit <key of your prompt> | -Type <role> [-Run] [-Subject <words>] [-Area] [-Items] [-Claims] (-Agent <id>: legacy)')
    notes, every = [], rows()
    if typ == 'kitty' and area and not a['unit']:
        notes += area_overlap(typ, run, area, [e for e in every if e.get('type') == 'kitty' and e.get('status') != 'left' and _age(e, util.now()) < stale and util.holder_alive(e) is not False])
    auto = bool(typ) and typ != 'coordinator' and agent in ('', typ)   # one coordinator per session: its role is its name
    from bossy.lib import supervise_report
    from crafty.lib import task_items
    if auto:   # a legacy row (area id or <type>-<run>) keeps its id
        old = sorted([e for e in every if run and area and e.get('type') == typ and e.get('run') == run and e.get('area') == area
                      and (not e.get('subject') or not a['subject'] or str(e.get('subject')) == str(a['subject']))   # another subject: another agent (a left retro row lent its id)
                      and (str(e.get('agent', '')).lower().startswith(typ.lower() + '-') or e.get('agent') in (area, f'{typ}-{run}'))],
                     key=lambda e: util.parse_at(e.get('joined')) or util.now())
        agent = old[-1]['agent'] if old else task_items.new_agent_id(typ, f'{typ}-{run}' if run else '', area, a['items'], a['subject'])
        notes.append(f'RUN-ID: you are {agent} (checkpoint, inbox: -Agent {agent})')
    if auto and run:
        try:
            task_items.naming(['check', 'run', run])
        except Exception as e:
            notes.append(re.sub(r'^kitbag\.py naming check run \S+: ', '', str(e)))
    agent = agent or typ
    from bossy.lib import budget as bud
    mn = bud.model_note()
    notes += [mn] if isinstance(mn, str) and mn else list(mn or [])
    now = util.now()
    mine = sorted(set(_claims(a['worktrees'])))
    same = [e for e in every if e.get('agent') == agent and str(e.get('run') or '') == run and e.get('status') != 'left']
    quiet = util.fparam('guard.warmSec') / 60 + 2   # past the longest wait a live agent sits in (Monitor, kit waits)
    own = units.caller_tx()

    def silent(e):   # no beat and nothing written to its transcript (the caller's own grows by this join)
        t = '' if _same_tx(e, own) else e.get('transcript')
        return _age(e, now) >= quiet and not (t and osp.exists(t) and (now.timestamp() - osp.getmtime(t)) / 60 < quiet)
    ck0 = util.checkpoint(agent, run) if run and same and not a['resume'] and all(silent(e) for e in same) else None
    if isinstance(ck0, dict) and not ck0.get('done') and ck0.get('next') != 'none':   # a resume prompt's join: the quiet row is its own (learny-12-p4)
        a['resume'] = True
        notes.append(f"RESUME: {agent} has a checkpoint in run {run} and its row is quiet: taking it over")
    quiet_m, rejoin_m = util.fparam('board.quietMinutes'), util.fparam('board.rejoinMinutes')
    # no claims, no -Session: two spawns of one id -> PARALLEL
    rj = [e for e in same if not a['resume'] and (mine or (a['session'] and e.get('session') == a['session'])) and _age(e, now) < rejoin_m
          and '|'.join(sorted(set(_claims(e.get('worktrees'))))) == '|'.join(mine)]
    rejoin = max(rj, key=lambda e: util.parse_at(e.get('joined')) or now) if rj else None
    if a['unit'] and a['session'] and (own := next((e for e in same if e.get('session') == a['session'] and e.get('unit')), None)):   # its context was cut: the same agent again
        rejoin = own

    def fresh_tx(e):
        t = e.get('transcript')
        return bool(t) and osp.exists(t) and (now.timestamp() - osp.getmtime(t)) / 60 < stale / 6
    def held(e):   # no holder process found (detached, non-Claude): a row under board.quietMinutes is kept below, so it is a peer too
        hl = util.holder_alive(e)
        return hl is True or (hl is None and _age(e, now) < quiet_m)
    peer = [e for e in same if not (a['resume'] or rejoin) and held(e) and (_age(e, now) < stale or fresh_tx(e))]
    other = [e for e in every if not auto and not a['resume'] and run and e.get('run') and (not a['session'] or e.get('session') != a['session'])
             and typ != 'coordinator' and e.get('agent') == agent and str(e.get('run')) != run and e.get('status') != 'left'
             and held(e) and _age(e, now) < stale]   # one id in two live runs shares leases (retro)
    if other:
        return _refused(1, f"REFUSED board join: agent id {agent} is live in run {other[0]['run']}; give this agent another id")
    tx = units.caller_tx()
    try:
        twins = _twins(tx, typ, run, a['items'], every)
    except Exception as e:   # noqa: BLE001 (an odd config never keeps a tester off the board)
        twins = []
        notes.append(f'second-tester check not run: {type(e).__name__}: {e}')
    for e, tail, env, ids in twins:
        if not (tail.get('killed') or tail.get('cut')) and (tail.get('waits') or not tail.get('ended')) and (_age(e, now) < stale or _tx_moved(e, every)):
            return _refused(1, f"REFUSED board join: {e.get('agent')} (run {e.get('run') or '-'}, session {e.get('session')}) still tests {', '.join(ids)} on {env}. Test nothing, tell the coordinator: "
                               'one of you is stopped, or your checks differ: then join with -Items <your check ids>')
    if peer:
        b = agent
        if auto:
            agent = task_items.new_agent_id(typ)
            notes = [x if not x.startswith('RUN-ID: ') else f'RUN-ID: you are {agent} (checkpoint, inbox: -Agent {agent})' for x in notes]
        else:
            n, ids = 2, {e.get('agent') for e in active(stale)}
            while f'{b}-{n}' in ids:
                n += 1
            agent = f'{b}-{n}'
        same = []
        notes.append(f"PARALLEL: {b} runs in session {peer[0].get('session')}: you are {agent}")
    if rejoin:
        tok, joined = rejoin['session'], rejoin.get('joined')
        notes.append(f'REJOIN: same agent, run and claims within {util._num(rejoin_m)} min - reusing session {tok}')
    else:
        tok, joined = re.sub(r'[\\/:*?"<>|\s]', '-', agent) + '-' + uuid.uuid4().hex[:8], paths.kit_stamp('stored', now)
    tobe = dict(agent=agent, type=typ, run=run, area=area, items=','.join(a['items']), worktrees=config.split_list(a['worktrees']), session=tok)
    early = _heirs(tobe)
    who, reserved = (str((r0.get('last') or {}).get('name') or ''), work.parse_key(a['unit'])[2]) if a['unit'] else (agent, 0)
    if not reserved and (why := _join_waits({**tobe, 'agent': who}, early, every)):   # a key with its number: the start asked before it printed it
        return _refused(1, f'HELD {agent}: {why}. Stop without writing and tell the coordinator')
    pushed = osp.splitext(supervise_report.inbox_file(agent))[0] + '.pushed'
    if osp.exists(pushed):
        os.remove(pushed)
    ukey, rec = '', {}
    if a['unit'] or typ in work.TYPES:   # before any row is taken over: a unit another agent has changes nothing
        try:
            rec, ukey = units.take(a['unit'], agent, tok, a)
        except (work.Held, KeyError) as e:
            if a['unit']:
                return _refused(1, f"HELD {e.args[0]}. Stop without writing and tell the coordinator (your own second join: add -Session <your SESSION>)")
            notes.append(f'no work record: {e.args[0]}; board row and checkpoint hold your place')
        except (work.Lost, OSError, ValueError, RuntimeError) as e:
            if a['unit']:
                raise
            notes.append(f'no work record: {e}; board row and checkpoint hold your place')
    try:
        fixed = wip.repair(rec) if rec.get('place') else []
    except Exception as e:   # the claim is taken: the join goes on
        fixed = [f'REPAIR not finished: {e}; look at git status in the worktree first']
    on = bool(a['unit'] or rec.get('parts') or rec.get('now') or rec.get('place'))   # it goes on with work begun before
    if (wt := (rec.get('place') or {}).get('worktree')) and osp.isdir(wt):
        a['worktrees'] = [*config.split_list(a['worktrees']), *([] if norm(wt) in mine else [wt])]
        mine = sorted({*mine, norm(wt)})
    for w in rec.get('trees') or []:   # its other worktrees, unless a live agent has them now
        if osp.isdir(w) and norm(w) not in mine and not any(norm(w) in _claims(e.get('worktrees')) for e in active(stale) if e.get('session') != tok):
            a['worktrees'] = [*config.split_list(a['worktrees']), w]
            mine = sorted({*mine, norm(w)})
    if rec.get('trees'):   # one a live agent has now is not named as yours
        rec['trees'] = [w for w in rec['trees'] if norm(w) in mine]
    closing = []   # written once the new row is: a join that dies between leaves the old row, not a row taken over by nobody
    for o in [o for o in same if o.get('session') != tok]:   # the dead pid is the join shell's: not alone
        alive = o.get('pid') and proc.pid_alive(o['pid'], o.get('pidStart'))
        age = _age(o, now)
        shared = [c for c in _claims(o.get('worktrees')) if c in mine]
        hl = util.holder_alive(o)   # one session's agents share its process: a live holder loses its row only to -Resume
        why = (f"its session process {o.get('holderPid')} is gone (crash or restart)" if hl is False
               else f'no heartbeat for {int(age)} min' if not alive and age >= quiet_m and hl is None
               else ('-Resume' + (f" on {', '.join(shared)}" if shared else '')) if a['resume'] and (shared or not mine) else None)
        if not why:
            if age >= quiet_m:
                notes.append(f"QUIET: session {o.get('session')} of a live session process, last beat {_hm(o.get('beat'))}: kept (a crashed one: join -Resume)")
            continue
        try:
            closing.append(o['_file'])
            notes.append(f"TAKEOVER: replaced session {o.get('session')} ({why}; joined {_hm(o.get('joined'))}, last beat {_hm(o.get('beat'))})")
        except Exception as e:
            notes.append(f"could not take over session {o.get('session')}: {e}")
    for e, tail, *_ in twins:
        if tail.get('killed') or tail.get('cut'):   # it works again by mistake, or after the limit resets: its next beat tells it to stop
            closing.append(e['_file'])
            notes.append(f"TAKEOVER: {e.get('agent')} was stopped or died on the same env and task: its row is closed")
    me = dict(agent=agent, type=typ or os.environ.get('CLAUDE_AGENT_TYPE', ''), session=tok, run=run, subject=a['subject'], area=area,
              items=','.join(a['items']), worktrees=config.split_list(a['worktrees']), contracts=a['contracts'], status='working',
              joined=joined, beat=paths.kit_stamp('stored', now), pid=os.getpid(), pidStart=proc.pid_start(os.getpid()), **(proc.holder() or {}),
              callerSession=os.environ.get('CLAUDE_CODE_SESSION_ID', ''), **({'unit': ukey} if ukey else {}), **({'transcript': tx} if tx else {}))   # the session that spawned it: the dashboard's session group with no transcript
    bg = bud.budget(tool=a['tool'], model=a['model'], role=me['type']) or {}
    me.update(tool=bg.get('tool'), model=bg.get('model'), budget=bg.get('budget'), handoff=bg.get('handoff'), capBy=bg.get('capBy'), spend=None)
    mf = osp.join(d, f'{tok}.json')
    with locks.locked(mf):
        jsonio.write_state(mf, me)
    for f in closing:
        try:
            _set(f, status='left', takenOverBy=tok, takenOverAt=paths.kit_stamp('stored', now))
        except Exception as e:
            notes.append(f'could not close the replaced row {osp.basename(f)}: {e}')
    if tx:
        bind(tok, tx)
    asked = {h.get('session') for h in early} if not reserved else set()
    hos = [h for h in (early if me['worktrees'] == tobe['worktrees'] else _heirs(me)) if h.get('session') in asked or not _join_waits({'type': typ}, [h], [])]   # its unit's worktree may name one more
    ho = _continue(hos, tok)
    if hos and not ukey and not a['unit'] and typ in work.TYPES:   # the handed-off unit held this task until now
        try:
            rec, ukey = units.take('', agent, tok, a)
            _set(mf, unit=ukey)
            units.adopt(ho, tok)   # told already
            notes = [x for x in notes if not x.startswith('no work record: ')]
        except (work.Held, work.Lost, KeyError, OSError, ValueError, RuntimeError):
            pass   # the note already says it
    ck = util.checkpoint(agent, run)
    if ukey and rec['claims']['work'].get('n') == 1 and not rec.get('parts') and isinstance(ck, dict) and not ck.get('done') and ck.get('next') != 'none' \
            and (not run or not ck.get('run') or ck.get('run') == run) and ck.get('steps'):
        try:   # a kitty from before the record: its finished steps go in once
            with work.change(ukey) as r:
                for s in ck['steps']:
                    work.add_part(r, s.get('step') or '', s.get('evidence') or s.get('head') or '')
                    r['parts'][-1]['at'] = s.get('at') or r['parts'][-1]['at']
                if ck.get('next'):
                    r['now'] = {**(r.get('now') or {}), 'next': ck['next']}
        except (work.Held, work.Lost, OSError, ValueError, RuntimeError) as e:
            notes.append(f'work record not written: {e}')
    st = (ck.get('steps') or [{}])[-1] if isinstance(ck, dict) else {}
    behind = st.get('step') and (st['step'], st.get('evidence') or st.get('head') or '') not in {(x.get('part'), x.get('proof')) for x in rec.get('parts') or []} \
        and _at(st) > max([clock.parse(x.get('at')) or clock.MIN for x in rec.get('parts') or []], default=clock.MIN)   # a step the record never got, newer than its last part
    if ukey and on:
        util.emit(fixed + units.place_lines(rec, ukey))
    if (behind or not (ukey and on)) and isinstance(ck, dict) and not ck.get('done') and ck.get('next') != 'none' and (not run or not ck.get('run') or ck.get('run') == run):
        rb, cf = util.resume_brief_file(agent, run), paths.checkpoint_file(agent, run)
        print(f"CHECKPOINT: start at step '{ck.get('next')}': {f'{rb} (bossy.py start verified it), ' if osp.exists(rb) else ''}{re.sub(r'json$', 'md', cf)}."
              ' Done steps: verify (sha, MR, doc exist), never redo; an uncommitted diff is the interrupted step\'s work: keep it')
    act = [e for e in active(stale) if e.get('session') != tok]
    near = [e for e in act if (run and str(e.get('run') or '') == run) or any(c in mine for c in _claims(e.get('worktrees')))]
    far = [e for e in act if e not in near]
    if a['unit']:
        near = []   # its place is printed: no overview
    elif typ == 'coordinator' or not act:
        _print(act)
    else:   # a crew join: its run's peers one line per run, other runs counted
        util.emit(bud.show_board_rows(near, brief=True)) if near else print('board: nobody else in your run')
        groups = {}
        for e in far:
            k = str(e.get('run') or '')
            groups[k] = groups.get(k, 0) + 1
        if groups:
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
    print(f"budget: {bg.get('budget')} tokens, handoff at {bg.get('handoff')} ({bg.get('capBy')}), never earlier")
    if bg.get('mismatch'):
        print(bg['mismatch'])
    print(f'SESSION {tok}   (pass -Session {tok} to beat / check / leave)')   # last: a cut tail keeps it (learny-5 p8)
    return 0


# ---- beat
def _beat(a, d, stale):
    from bossy.lib import supervise_report
    s = a['session'] or supervise_report.find_caller_session('board beat')
    f = osp.join(d, f'{s}.json')
    if not s or not osp.exists(f):
        return _refused(3, f"board beat: unknown session '{s or ''}': board join first, then beat with the SESSION it prints")
    got = {}

    def ch(x):   # a beat proves it lives: a reaped row is back, no crash mark
        if x.get('status') == 'left' and x.get('takenOverBy'):
            got['taken'] = x
            return None
        x['beat'] = paths.kit_stamp()
        h = proc.holder()
        if h.get('holderPid') and h['holderPid'] != x.get('holderPid') and util.holder_alive(x) is not True and (_tx_moved({**x, 'status': ''}) or not x.get('transcript')):
            x.update(h)   # resumed in a new session process: the row follows it (a dead holder had each health mark it crashed again)
        if a['status']:
            x['status'] = a['status']
        elif x.get('status') == 'left' and not x.get('handoffBrief'):
            x['status'] = 'working'
            for k in ('finished', 'stopped', 'paused', 'closedBy'):   # it works again: an old end mark would hide its next cut
                x.pop(k, None)
        if x.get('status') != 'left':   # still left (it handed off once): audit recover's mark goes on holding its worktree
            x.pop('leftBy', None)
        if x.get('crashed') and x.get('status') != 'left':
            x.update(crashed=None, resumedAt=x['beat'])   # crash._event reads it: this agent is back
        got['me'] = x
        return x
    util.update_entry(f, ch)
    if got.get('taken'):
        t = got['taken']
        return _refused(1, f"TAKEN OVER: session {t.get('takenOverBy')} replaced {s} at {_hm(t.get('takenOverAt'))}. Stop without writing and tell the coordinator.")
    me, ho = got.get('me') or {}, None
    work.note(me)   # it lives: its claim follows a new session process
    from _kit import adapters, os_, status
    rt = adapters.invoke('transcript', status.transcript_kind(me['tool']), 'root') if me.get('tool') else None
    from bossy.lib import units
    tf = _bind_late(me, tx) if (tx := units.caller_tx()) else me.get('transcript')
    if not tf and rt and not (me.get('txTry') and util.minutes_since(me['txTry']) < util.fparam('supervise.transcriptRetryMinutes', None)):
        _set(f, txTry=paths.kit_stamp())
        tf = supervise_report.find_transcript(f'(pass -Session {s} to beat', rt.get('filter'), rt.get('dir'))
    sp = os_.spend(tf) if tf else None
    if tf and not sp and not me.get('transcript'):
        _set(f, transcript=tf)
    from bossy.lib import supervise_resources
    if sp:
        from bossy.lib import budget as bud, usage_context
        budget = bud.budget
        bg = budget(model=sp['model'], role=me.get('type')) if sp.get('model') and sp['model'] != me.get('model') else \
            {k: me.get(k) for k in ('budget', 'handoff', 'model', 'capBy')}
        _set(f, transcript=tf, spend=sp.get('spend'), model=bg.get('model'), budget=bg.get('budget'), handoff=bg.get('handoff'), capBy=bg.get('capBy'))
        print(f"budget: spend {sp.get('spend')} / {f'{bg.get('handoff')} ({bg.get('capBy')})' if bg.get('handoff') else bg.get('budget')}")
        if bg.get('handoff') and sp.get('spend', 0) >= bg['handoff']:
            ho = sessions.handoff_line(me, s, f"spend {sp.get('spend')} >= {bg['handoff']}")
        else:   # Claude Code: its hook asked first (one record)
            util.emit(usage_context.ctx_check_line(tf, sp.get('spend'), (budget(model=bg.get('model'), role=me.get('type')) or {}).get('design')))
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
        from bossy.lib import storage
        storage.storage_tick()
    except Exception:
        pass
    for m in supervise_report.read_inbox_new(me.get('agent')) or []:
        print(f'MESSAGE (follow it; a rule holds for the rest of your run): {m}')
    pz = util.active_pause(me.get('run') or '', me.get('agent') or '')
    if pz:
        from _kit import stops
        util.emit(stops.STOP_LINE.format(why=pz.get('reason') or 'stop'))
    w = warnings(me, active(stale))
    if w:
        print('WARNINGS:')
        util.emit([f'  {x}' for x in w])
        if any(not x.startswith('STALE:') for x in w):
            return 1
    return 0


# ---- check: a worktree's one writer, or a CONTEXT-CHECK answer
def claim_worktree(session, wt):
    """The worktree on the session's row and as the place of its unit -> 0, or 1: a handoff there waits for the owner, nothing is claimed."""
    def ch(x):
        if norm(wt) not in _claims(x.get('worktrees')):
            x['worktrees'] = config.split_list(x.get('worktrees') or []) + [full(wt)]
        return x
    me = jsonio.read_json(osp.join(board_dir(), f'{session}.json')) or {}
    hos = [h for h in handoffs(1e6, session) or [] if worktree_heir(h, {**me, 'worktrees': [wt]})]
    if why := _join_waits({'type': me.get('type')}, hos, []):
        return _refused(1, f'HELD {wt}: {why}. Write nothing there and tell the coordinator')
    util.update_entry(osp.join(board_dir(), f'{session}.json'), ch)
    from bossy.lib import units
    _continue(hos, session)   # claimed after the join
    row = work.caller(session=session)
    at = (units.unit_of(row).get('place') or {}).get('worktree')
    if osp.isdir(wt) and not (at and osp.isdir(at) and norm(at) != norm(wt)):   # a second tree is a claim, not the place
        util.emit(work.note(row, revive=False, place={'worktree': full(wt), 'branch': proc.git_out(wt, 'branch', '--show-current')}) or None)
    return 0


def _check(a, d, stale):
    from bossy.lib import usage_context
    if a['decision']:
        if not a['ctx'] or not a['reason']:
            miss = ' and '.join(f for f, v in (('-Reason', a['reason']), ('-Ctx', a['ctx'])) if not v)
            raise cli.Stop(f'board check -Decision continue|handoff -Reason <why> -Ctx <key> [-Session <token>]: {miss} missing', usage=True)
        cr = usage_context.set_ctx_check(a['ctx'], a['decision'], a['reason'], osp.join(d, f"{a['session']}.json") if a['session'] else '')
        util.emit(cr)
        return 1 if str(cr or '').startswith('board check: no ') else 0
    if not a['worktree']:   # omitted: the linked kit worktree the caller stands in (never the main checkout)
        top = proc.git_out('', 'rev-parse', '--show-toplevel')
        gd, cd = (osp.normcase(osp.abspath(proc.git_out('', 'rev-parse', *o) or '')) for o in (('--absolute-git-dir',), ('--path-format=absolute', '--git-common-dir')))
        a['worktree'] = full(top) if top and gd != cd and osp.isfile(osp.join(top, 'kitlib', 'bossy', 'bossy.py')) else ''
    if not a['worktree'] and a['session'] and not (top and gd != cd):   # outside any linked worktree: the one folder the row claims
        row = jsonio.read_json(osp.join(d, f"{a['session']}.json")) or {}
        held = [w for w in config.split_list(row.get('worktrees') or []) if osp.isdir(w) and norm(w) != norm(paths.main_clone())]
        a['worktree'] = held[0] if len(held) == 1 else ''
    if not a['worktree']:
        raise cli.Stop('board check: -Worktree missing and the cwd is no linked kit worktree; run from one, or pass -Worktree <wt> -Session <token>; a CONTEXT-CHECK answer: -Decision continue|handoff -Reason <why> -Ctx <key>', usage=True)
    mine = norm(a['worktree'])
    others = [e for e in active(stale) if e.get('session') != a['session'] and mine in _claims(e.get('worktrees'))]
    if others:
        said = [f"OTHER WRITER: {a['worktree']}: {e.get('agent')} (session {e.get('session')}, status {e.get('status')}, beat {_hm(e.get('beat'))})" for e in others]
        log.CALL['why'] = '; '.join(said)
        util.emit(said)
        return 1
    if a['session'] and claim_worktree(a['session'], a['worktree']):   # claimed: cleanup keeps it
        return 1
    print(f"ok: no other active agent claims {a['worktree']}")
    return 0


# ---- leave
def _leave_stopped(a, every):
    """-Status stopped: the coordinator stopped a workflow: its rows close; leases and checkpoints stay for resume."""
    run = a['run']
    if not run or a['session'] or (a['status'] == 'parked' and not a['agent']):
        return _refused(2, 'usage: board leave -Run <run> -Status stopped (every open row of a workflow you stopped) | '
                           '-Run <run> -Agent <row or step> -Status stopped|parked [-Reason <why>] (one row: closed, or shown STOPPED)')
    if a['agent']:
        return _leave_row(a, every)
    gone =[e for e in every if e.get('status') != 'left' and e.get('run') == run and str(e.get('type') or '') != 'coordinator']
    if not util.active_pause(run) and not a['force'] and (not gone or any(util.holder_alive(e) is not False for e in gone)):
        return _refused(1, f'refused: no stop covers run {run} (its agents may still work); bossy.py stop -Run {run} first, or -Force for a workflow you stopped')   # refused-ok: compare pins the legacy text
    for e in gone:
        _set(e['_file'], status='left', stopped=paths.kit_stamp(), closedBy='workflow stopped')
        work.end(e)
    print(f"left (workflow stopped): {len(gone)} row(s) of run {run}{': ' + ', '.join(e.get('agent', '') for e in gone) if gone else ''}; bossy.py start brings them back at their last checkpoint")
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
        return _refused(1, f'REFUSED board leave: {name} ({run}) still beats; -Force for a row you stopped')
    for e in mine:
        _set(e['_file'], status='left', closedBy=why, **({'paused': at, 'beat': at} if park else {'stopped': at}))
        work.end(e)
    steps = mark_steps(run, name, {'state': 'paused' if park else 'stopped', 'at': at, 'why': why}, util.read_json_files(paths.kit_path('launches')))
    if not mine and not steps:
        return _refused(1, f'no open board row or workflow step {name} in run {run}')
    print(f"{'parked (shown STOPPED)' if park else 'left (stopped)'}: {', '.join([e.get('agent', '') for e in mine] + steps)} of run {run}: {why}")
    return 0


def _leave(a, d, stale):
    every = rows()
    if a['status'] in ('stopped', 'parked'):
        return _leave_stopped(a, every)
    s, agent, run = a['session'], a['agent'], a['run']
    mine = [e for e in every if e.get('agent') == agent and e.get('status') != 'left' and (not run or e.get('run') == run)] if not s and agent else []
    from bossy.lib import supervise_report, units
    from crafty.lib import wt_pool
    tx = '' if s or a['force'] or not agent else units.caller_tx()
    if own := [e for e in every if e.get('agent') == agent and (not run or e.get('run') == run) and _same_tx(e, tx)]:
        s = max(own, key=lambda e: (e.get('status') != 'left', str(e.get('joined') or '')))['session']
    elif mine and not a['force']:   # token lost: the agent's newest live row
        s = sorted(mine, key=lambda e: (util.holder_alive(e) is not False, str(e.get('beat') or '')), reverse=True)[0]['session']
    elif a['force'] and not s:   # else a gone / quiet one
        act = {e.get('session') for e in active(stale)}
        g = [e for e in mine if util.holder_alive(e) is False or e.get('session') not in act]
        s = g[0]['session'] if g else ''
    elif not s and not agent:
        s = supervise_report.find_caller_session()
    f = osp.join(d, f'{s}.json')
    from bossy.lib import outcomes, supervise_resources
    if not s or not osp.exists(f):
        lm = outcomes.leave_miss(s, agent, run, a['force'], every, stale)
        util.emit(lm.get('text'))
        return int(lm.get('code') or 0)
    handoff = a['handoff']
    mine = jsonio.read_json(f) or {}
    gone = (f"session {mine['takenOverBy']} replaced you" if mine.get('takenOverBy')
            else 'handed off' if mine.get('status') == 'left' and mine.get('handoffBrief') and not handoff else '')
    if own and mine.get('status') == 'left' and not gone:   # left already: a second leave closes nothing more
        lm = outcomes.leave_miss('', agent, run, False, own, stale)
        util.emit(lm.get('text'))
        return int(lm.get('code') or 0)
    if gone and not a['force']:
        later = next((e['session'] for e in every if e.get('session') != s and e.get('status') != 'left' and e.get('agent') == mine.get('agent')
                      and _same_tx(e, mine.get('transcript'))), '')
        gone = f'your later session {later} is still open (board leave -Session {later})' if later else gone
        print(f'already left, {gone}: nothing changed')
        return 0
    halted = bool(util.active_pause(str(mine.get('run') or ''), str(mine.get('agent') or '')))
    paused = halted or a['status'] in ('open', 'paused')   # the checkpoint, leases and place stay, never "done": a stop, or work its agent leaves open (paused: the word of prompts before `stop`)
    if not a['force'] and not paused:
        ck = outcomes.leave_check(f)
        if ck:
            util.emit(ck)
            return 1
    left, cut = {}, bool(a['force'] and not a['session'] and not handoff and not paused and units.is_open(mine))   # forced for a quiet or gone agent: its open unit is cut, not done

    def ch(x):
        x['status'], x['beat'], x['crashed'] = 'left', paths.kit_stamp(), paths.kit_stamp() if cut else None   # a leave ends a crash mark: never revived
        x.pop('leftBy', None)
        if handoff:
            x['handoffBrief'] = handoff
        if paused:
            x['paused'] = x['beat']
        left.update(x)
        return x
    util.update_entry(f, ch)
    la, lr = left.get('agent', ''), str(left.get('run') or '')
    if handoff:
        work.note(left, next_=f'read the handoff {handoff}, go on there')
    if not cut:   # cut: the claim stays, so the unit is offered after the board loses the row
        work.end(left, done=not paused and not handoff)
    twin = [e for e in every if e.get('agent') == la and e.get('session') != s and e.get('status') != 'left' and _live(e)]
    cf = paths.checkpoint_file(la, lr)
    if not paused and not cut:   # a handoff: the estimate was too low
        from _kit import params
        params.add_spend_obs(left, 'short' if handoff else 'ok')
    if not paused and not handoff and not cut and not twin and osp.exists(cf):   # next join starts fresh
        try:
            with locks.locked(cf):
                c = jsonio.read_json(cf)
                if isinstance(c, dict) and (not c.get('run') or str(c['run']) == lr):
                    c['done'] = True
                    jsonio.write_atomic(cf, json.dumps(c, indent=2, ensure_ascii=False))
        except Exception:
            pass
    by_holder = sorted({p['agent'] for p in util.read_json_files(paths.kit_path('phones'))   # its phone leases under another id (test:T1hm, holder T1)
                        if p.get('agent') and p['agent'] != la and str(p.get('holder') or '') == la and p.get('holderPid')
                        and str(p['holderPid']) == str(left.get('holderPid') or '')})
    if not paused and not handoff and not twin:   # paused / handed off: successor keeps them
        util.emit(supervise_resources.release_agent([la] + by_holder, f'left the board ({s})', s))
    if not paused:   # shells, queued wt leases die with it
        try:
            supervise_resources.stop_left_shells(left)
        except Exception:
            pass
        if not twin:
            wt_pool.remove_pool_waits(la)
    if paused:
        print(f"left ({s}) {'under a stop' if halted else 'with open work'}: your checkpoint and leases are kept{'; end your turn, status stopped' if halted else ''}")
        return 0
    print(f"left ({s}){f': handoff brief {handoff} (a fresh agent continues: board join prints CONTINUE)' if handoff else ''}")
    more = [e for e in every if left.get('transcript') and e.get('transcript') == left['transcript'] and e.get('session') != s and e.get('status') != 'left']
    if more:
        print('still on the board from this transcript, its shells stay: ' + ', '.join(f"{e.get('agent')} ({e.get('session')})" for e in more) + '; finished there too: board leave -Session <it>')
    return 0


# ---- msg / inbox
def _msg(a, d, stale):
    agent, to, text, kind = a['agent'], a['to'], a['text'], a['kind']
    sf = osp.join(d, f"{a['session']}.json")
    if not agent:   # sender: -Session, else env
        agent = (jsonio.read_json(sf) or {}).get('agent', '') if a['session'] and osp.exists(sf) else (os.environ.get('KIT_AGENT') or os.environ.get('CLAUDE_AGENT', ''))
    if not to and text and agent not in ('', 'coordinator') and kind in ('question', 'blocked'):   # both reach the coordinator (crew "Messages"); 12-25: 2 agents left -To out
        to = 'coordinator'
        print(f'board msg: no -To: a {kind} goes to the coordinator')
    if not (agent and to and text):
        miss = ', '.join(n for n, v in (('the sender (-From; no -Session, KIT_AGENT or CLAUDE_AGENT)', agent), ('-To', to), ('-Text', text)) if not v)
        raise cli.Stop(f"board msg: missing {miss}; e.g. board msg -From coordinator -To {to or 'kitty-1'} -Text '<message>' (the main session sends as coordinator)\n"
                       f"usage: board msg -Agent <me> (or -From) | -Session <token> -To <id> -Text '<message>' [-Kind {'|'.join(MSG_KINDS)}] [-Ref <id>]")   # Stop: the call log keeps the reason
    from bossy.lib import supervise_report
    from crafty.lib import task_items
    if not supervise_report.board_agent(to):   # a live id wins over an old alias of the same name
        to = task_items.resolve_agent_alias(to)
    if kind not in MSG_KINDS:
        raise cli.Stop(f"board msg: -Kind '{kind}' unknown ({', '.join(MSG_KINDS)})")
    if len(text) > 2000:
        raise cli.Stop('board msg: text over 2000 chars: a file, -Ref it')
    act = active(stale)
    ids = [e.get('agent') for e in act if e.get('type') == to]
    if ids and to not in ids:
        return _refused(2, f"board msg: {to} is a type: to {', '.join(ids)}")
    r = supervise_report.send_board_msg(agent, to, text, kind, a['ref'])
    to = r if isinstance(r, str) and r else to   # $script:KitMsgTo: the resolved target
    held = any(e.get('agent') == to for e in act)
    print(f"sent to {to}{'' if held else ' (not on the board now: it reads it when it joins)'}")
    if to == 'coordinator' and kind in ('note', 'report'):
        print('  no ring: it shows with the next one. You need it now: send it again with -Kind question|blocked|red|landed|handoff|dispute|rollback')
    return 0


def _inbox(a):
    if not a['agent']:
        return _refused(2, 'usage: board inbox -Agent <me> [-All]')
    from bossy.lib import supervise_report
    if not osp.exists(supervise_report.inbox_file(a['agent'])):
        print('inbox: empty')
        return 0
    show = list(supervise_report.read_inbox_new(a['agent'], all_=a['all']) or [])
    util.emit(show or 'inbox: nothing unread')
    return 0


# ---- verbs: bossy.py board <action> · bossy.py release
@cli.aliases(worktrees=['claims'])
def board(action: Literal['join', 'beat', 'show', 'list', 'check', 'leave', 'msg', 'inbox', 'help'] = 'show', *rest, agent='', area='', items: list = None,
          worktrees: list = None, run='', contracts='', session='', status='', worktree='', resume=False, type_='', to='', text='', all_=False,
          model='', tool='', handoff='', force=False, kind='note', ref='', decision: Literal['', 'continue', 'handoff'] = '',
          reason='', ctx='', subject='', from_='', unit=''):
    """Manage agent coordination board entries, heartbeats, messages, and conflict checks."""
    if from_ and action != 'msg':
        raise cli.Stop(f'board {action}: -From is for msg only (the sender); use -Agent', usage=True)
    agent = agent or from_   # msg: -From is the sender, as -Agent
    if rest and action != 'msg':
        raise cli.Stop(f"board {action}: A positional parameter cannot be found that accepts argument '{rest[0]}'.")
    if action == 'msg':   # an id holds no space: words a scalar id flag joined (-Session X <to> <text>) are the positionals (FLT-2)
        ids = [str(v or '').split() for v in (session, agent, to)]
        (session, agent, to), rest = [w[0] if w else '' for w in ids], (*[x for w in ids for x in w[1:]], *rest)
    if rest:   # msg: `board msg <to> words...` or -To <id> with unquoted words after -Text
        words = [str(x) for x in rest]
        to = to or words.pop(0)
        text = ' '.join(([text] if text else []) + words)
    if action == 'help':
        util.emit(['  board join|beat|check|leave|show|msg|inbox -Agent -Run [-Subject <words>: the run label] [-Claims] [-Session] [-Tool] [-Kind] [-Ref]   agent board, messages;',
                   '    check -Decision continue|handoff -Reason <why> -Ctx <key>: answers a CONTEXT-CHECK (board beat, the Claude Code hook)'])
        return 0
    d, stale = board_dir(), util.fparam('idle.beatMinutes')
    from bossy.lib.decide import contracts_name   # the rendered name, as decide ask writes it
    a = dict(agent=agent, area=area, items=list(items or []), worktrees=[full(w) for w in config.split_list(worktrees or [])], run=run, contracts=contracts_name(contracts), session=session,
             status=status, worktree=full(worktree), resume=resume, type=type_, to=to, text=text, all=all_, model=model, tool=tool, handoff=handoff,
             force=force, kind=kind, ref=ref, decision=decision, reason=reason, ctx=ctx, subject=subject, unit=unit)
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


def _at(st):
    """A checkpoint step's `at` as an instant (mixed Z and +05:30 stamps); unreadable = oldest."""
    return clock.parse(st.get('at')) or clock.MIN


def mid_loop(a):
    """The newest local-loop checkpoint evidence of agent a when it is not PASS while a worktree slot is held, else ''."""
    if not any(isinstance(x, dict) and x.get('agent') == a and not x.get('parked') for x in util.read_json_files(paths.kit_path('wt-slots'))):
        return ''
    last = None
    for f in glob.glob(osp.join(glob.escape(paths.kit_path('agents')), glob.escape(a), 'resume*.json')):
        for st in (jsonio.read_json(f) or {}).get('steps') or []:
            if str(st.get('step', '')).lower() == 'loop' and (not last or _at(st) >= _at(last)):
                last = st
    ev = str((last or {}).get('evidence', ''))
    return '' if not last or (re.search(r'\bPASS\b', ev) and not re.search(r'\b(FAIL|BLOCKED)\b', ev)) else ev[:80] or 'no result'


def release(agent: list = None, reason='agent finished', force: bool = False):
    """Release all active leases held by named agent(s); returns exit code 1 if any release fails.
    An agent whose last local loop is not PASS keeps its slot and env layer (-Force releases; leave, run close and reclaim always do)."""
    ids = config.split_list(agent or [])
    if not ids:
        cli.stop('usage: bossy.py release -Agent <id>[,<id>] [-Reason <why>] [-Force]')
    from bossy.lib import supervise_resources
    kept = {} if force else {a: m for a in ids if (m := mid_loop(a))}
    out = [f'{a}: KEPT slot and env layer: local loop not PASS ({m}); mid-run: finish the loop first; at the end your board leave frees them (release -Force: now)' for a, m in kept.items()]
    out += list(supervise_resources.release_agent([a for a in ids if a not in kept], reason) or []) if len(kept) < len(ids) else []
    out += list(supervise_resources.release_agent(list(kept), reason, keep=('slot', 'env')) or []) if kept else []
    util.emit(out)
    return 1 if any(re.search(r': FAILED ', str(x)) for x in out) else 0


# ---- handoffs: a budget handoff and its successor
def _items(s):
    return sorted(x for x in re.split(r'[,\s]+', str(s or '')) if x)


def run_lineage(ho, row):
    """Return True if two rows share a run or same type and area on a suffixed lineage."""
    strip = lambda r: re.sub(r'(?<=\d)[a-z]$', '', str(r or ''))
    alike = any(str(ho.get(k) or '') and str(row.get(k) or '') == str(ho[k]) for k in ('area', 'subject')) or bool(_items(ho.get('items'))) and _items(row.get('items')) == _items(ho.get('items'))
    return str(row.get('run')) == str(ho.get('run')) or bool(ho.get('run') and ho.get('type') and row.get('type') == ho.get('type') and alike
                                                                and str(row.get('area') or '') == str(ho.get('area') or '') and strip(row.get('run')) == strip(ho.get('run')))


def area_heir(ho, row):
    """Return True if another agent of the same type works on the same area, items, or worktree within a run."""
    return (str(row.get('run')) == str(ho.get('run')) and row.get('agent') != ho.get('agent') and (not ho.get('type') or not row.get('type') or row['type'] == ho['type'])
            and ((str(ho.get('area') or '') and str(row.get('area') or '') == str(ho['area'])) or (str(ho.get('items') or '') and _items(row.get('items')) == _items(ho['items']))
                 or bool(set(_claims(row.get('worktrees'))) & set(_claims(ho.get('worktrees'))))))


def worktree_heir(ho, row):
    """True when the same type claims the same kit worktree, whatever id or run it joined under (a kit worktree's name is never reused; a pool slot's path is)."""
    kit = lambda r: {w for w in _claims(r.get('worktrees')) if w.rstrip('/').endswith('-.claude')}
    return row.get('agent') != ho.get('agent') and row.get('type') == ho.get('type') and bool(kit(ho) & kit(row))


def _end_closed(ho):
    """A closed handover's unit is finished: an open record keeps its worktree and branch from the next unit."""
    try:
        rec = work.read(work.parse_key(ho['unit'])[0]) if ho.get('unit') else None
    except (work.Lost, OSError, KeyError, ValueError):
        return
    if rec and not rec.get('done'):
        work.end(ho, done=True)


def handoffs(hours=48, except_='', close=False):
    """Collect open handoffs and close completed ones (`continuedBy: 'closed: <why>'`)."""
    rows, tr = read_json_files(paths.kit_path('board')), None
    n, joined = util.now(), None
    out = []
    for ho in rows:
        bt = parse_at(ho.get('beat'))
        if close and str(ho.get('continuedBy') or '').startswith('closed: '):   # closed before its unit ended with it
            _end_closed(ho)
        if not ho.get('handoffBrief') or ho.get('continuedBy') or not bt or (n - bt).total_seconds() / 3600 >= hours:
            continue
        if joined is None:
            joined = [(t, r) for r in rows if (t := parse_at(r.get('joined')))]
        if any(t > bt and r.get('session') not in (except_, ho.get('session'))
               and ((r.get('agent') == ho.get('agent') and (str(r.get('run')) == str(ho.get('run')) or not ho.get('run') or ho.get('agent') == ho.get('type')))   # no run: its id rejoining under a run continues it
                    or (r.get('agent') != ho.get('agent') and run_lineage(ho, r) and str(r.get('run')) != str(ho.get('run'))) or area_heir(ho, r) or worktree_heir(ho, r)) for t, r in joined):
            continue
        if tr is None:
            tr = jsonio.read_tracking() or {}
        why = handoff_done(ho, rows, tr, except_)
        if why and close and ho.get('_file'):
            util.update_entry(ho['_file'], lambda x, w=why: dict(x, continuedBy=f'closed: {w}'))
            _end_closed(ho)
        if not why:
            out.append(ho)
    return out


def _unmerged(run):
    from bossy.lib.usage import _git
    return _git('branch', '--list', '--no-merged', 'origin/main', f'kit/{run}').strip()


def handoff_done(ho, rows, tr, except_=''):
    """Determine why a handoff has no remaining work to continue, or '' if still open."""
    from bossy.lib.usage import _l
    tasks = (tr or {}).get('tasks') or {}
    its = _items(ho.get('items'))
    if not its and ho.get('handoffBrief'):
        try:
            with open(ho['handoffBrief'], encoding='utf-8', errors='replace') as fh:
                hd = fh.readline()
        except OSError:
            hd = ''
        its = [t for t in tasks if str(t) in hd and re.search(('(?i)(?:tasks?\\s+|#)' if re.fullmatch(r'\d+', str(t)) else '(?<![A-Za-z0-9-])') + re.escape(str(t)) + '(?![A-Za-z0-9-])', hd)]
    if its and all(tasks.get(t) and (tasks[t].get('done') or tasks[t].get('allMergedAt') or re.fullmatch(r'closed|promoted|inTest|merged', str(tasks[t].get('status') or ''))) for t in its):
        return f"items {','.join(its)} merged"
    bt = parse_at(ho.get('beat'))
    if ho.get('run'):
        lr = [x for x in read_json_files(paths.kit_path('launches'), 'self-*.json') if str(x.get('run')) == str(ho['run'])]
        if not [x for x in lr if not x.get('completed') or x.get('next') or x.get('budgetStopped')] and [x for x in lr if parse_at(x.get('completed')) and bt and parse_at(x['completed']) >= bt]:
            return f"run {ho['run']} finished"
    within = lambda r: r.get('joined') and parse_at(r['joined']) and bt and bt < parse_at(r['joined']) < bt + datetime.timedelta(hours=6)   # param-ok: handoff successor window
    nx = sorted((r for r in rows if r.get('session') != ho.get('session') and r.get('session') != except_ and ho.get('subject') and r.get('type') == ho.get('type')
                 and str(r.get('subject') or '') == str(ho['subject']) and within(r)), key=lambda r: str(r.get('joined')))
    if nx:
        return f"{nx[0].get('agent')} continued"
    wts = [w for w in _l(ho.get('worktrees')) if w]
    ho_its = ','.join(sorted(its))
    lin = sorted((r for r in rows if r.get('session') != ho.get('session') and r.get('session') != except_ and r.get('type') == ho.get('type') and r.get('status') == 'left'
                  and not r.get('handoffBrief') and within(r)
                  and ((ho.get('run') and re.fullmatch(re.escape(str(ho['run'])) + r'-\d+', str(r.get('run') or ''))) or re.fullmatch(re.escape(str(ho.get('agent'))) + r'-\d+', str(r.get('agent') or ''))
                       or (ho.get('type') == 'kitty' and bool(set(_claims(wts)) & set(_claims(r.get('worktrees'))))) or (ho_its and ','.join(_items(r.get('items'))) == ho_its))), key=lambda r: str(r.get('joined')))
    if lin and not (ho.get('type') == 'kitty' and ho.get('run') and _unmerged(ho['run'])):
        return f"{lin[0].get('agent')} ({lin[0].get('run')}) reported"
    from bossy.lib import units
    if ho.get('type') == 'kitty' and units.landed(ho):   # its record says so: no guess from a branch or folder that is gone
        return f"kit/{ho['run']} landed"
    return ''


def handoff_by_workflow(hh):
    """Return True while a workflow run managing this handoff is still live."""
    from bossy.lib import launch
    t = str(hh.get('transcript') or '')
    wd = osp.dirname(t)
    if not re.search(r'[\\/]workflows[\\/]wf_[^\\/]+[\\/]agent-[^\\/]+\.jsonl$', t):
        return False
    if not osp.exists(wd):
        return False
    if launch.run_end(wd):
        return False
    sm = 3 * fparam('supervise.stuckMinutes')
    bt = parse_at(hh.get('beat'))
    if not bt or (util.now() - bt).total_seconds() / 60 >= sm:
        return False
    own = [x for x in read_json_files(paths.kit_path('launches'), 'self-*.json') if re.match(r'^self-(buildy|testy)-', osp.basename(x.get('_file', ''))) and str(x.get('run')) == str(hh.get('run')) and not x.get('completed')]
    lw = status.workflow_last_write(wd)
    return bool(own) and (util.now() - parse_at(lw)).total_seconds() / 60 < sm
