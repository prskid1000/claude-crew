"""crafty checkpoint: atomic per-step resume-<run>.json + .md checkpoints and WIP snapshot pruning; -Brief writes
the resume brief (preserving hand-written briefs and writing generated sections to <name>.generated.md).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); the verb returns 0 ok · 1 refused (-Brief with uncommitted work) · 2 usage.
Sections: L19-39 wip · L42-64 loop · L67-176 verb"""
import contextlib, glob, os, re
import os.path as osp

from _kit import clock, host, leases, markdown, params, status, work
from _kit.cli import machine_level
from _kit.config import split_list
from _kit.jsonio import read_json, read_text, write_atomic, write_state
from _kit.paths import checkpoint_file, kit_path, kit_stamp, slug
from _kit.proc import git

STEPS = ['worktree', 'commit', 'goals', 'loop', 'mr', 'review', 'ci', 'doc', 'tracker', 'merge', 'done']   # each: a steps.registry.json leaf's stage or a _fixed dev.<stage> row (lint STEP-LEAF)
MARK = '<!-- checkpoint -->'


# ---- wip: git and the origin wip snapshot
def _git(d, *a):
    r = git(d, *a, timeout=60)   # param-ok: hang bound
    return r.code, r.out.strip()


def remove_wip_snapshot(d, br, why, tip=''):
    """origin wip/<branch> goes once the work is safe (checkpoint done; wt remove / release deleting the branch); -> a line or None."""
    wr = f'refs/remotes/origin/wip/{br}'
    if not br or _git(d, 'rev-parse', '-q', '--verify', wr)[0]:
        return None
    if tip:   # the snapshot holds dirty files the branch never had: a file not on the deleted tip keeps it
        own = [x for x in _git(d, 'diff', '--name-only', f'{wr}^', wr)[1].splitlines() if x]
        if own and _git(d, 'diff', '--quiet', wr, tip, '--', *own)[0]:
            return f'wip: origin/wip/{br} kept (files not on {tip[:8]})'
    from _kit import stops
    r = stops.push(d, '-q', 'origin', '--delete', f'wip/{br}', branch=br)
    if r.code:
        last = ((r.out or '') + '\n' + (r.err or '')).strip().splitlines()
        return f"wip: delete of origin/wip/{br} refused: {(last[-1] if last else '').strip()}"
    return f'wip: origin/wip/{br} deleted ({why})'


# ---- loop: a task's recorded local loop (the merge gate and bossy start read the same row)
def newest_loop(task, tracked, folder=''):
    """The newest `-Step loop` row of any agent for the task, or for a task sharing a tracked MR with it (retro 1124); None: no loop recorded."""
    mrs = set((tracked.get(task) or {}).get('mrs') or [])
    ids = {task} | {t for t, o in tracked.items() if mrs & set((o or {}).get('mrs') or [])}
    at = lambda s: clock.parse(s.get('at')) or clock.MIN   # an instant: text order put +05:30 after a newer Z
    last = None
    for f in glob.glob(osp.join(glob.escape(folder or kit_path('agents')), '*', 'resume*.json')):   # resume-<run>.json; old resume.json
        c = read_json(f)
        for s in (c.get('steps') or [] if isinstance(c, dict) else []):
            if str(s.get('step', '')).lower() == 'loop' and ids & set(re.split(r'[\s,;]+', str(s.get('item', '')))) and (not last or at(s) >= at(last)):
                last = s
    return last


def loop_passed(row):
    ev = str((row or {}).get('evidence', ''))
    return bool(re.search(r'\bPASS\b', ev) and not re.search(r'\b(FAIL|BLOCKED)\b', ev))


def owner_passed(ev):
    """Loop evidence 'PASS owner word: <their words>': it holds for any head; the two words elsewhere in the text do not."""
    return bool(re.search(r'(?i)\bPASS owner word\s*:\s*\S', ev or ''))


# ---- verb: step rows, the resume brief
def _gap_hours(agent, c):
    """This step's length (budget.stepHours): since max(board joined, last checkpoint), a live board entry only."""
    with contextlib.suppress(Exception):
        b = [x for x in status.read_json_files(kit_path('board')) if str(x.get('agent') or '') == agent and x.get('joined')
             and x.get('status') != 'left' and leases.holder_alive(x) is not False]
        if b and not c.get('done'):
            frm = clock.parse(b[0]['joined'], naive=True)
            last = clock.parse(c['steps'][-1].get('at'), naive=True) if c.get('steps') else None
            if last and last > frm:
                frm = last
            return (clock.now(naive=True) - frm).total_seconds() / 3600
    return None


def _row_at(v):
    s = str(v or '')
    return s[:16].replace('T', ' ')


def checkpoint(*, agent='', run='', step='', evidence='', item='', next='', dir='', leases: list = None, read: bool = False, notes='', brief='', no_push: bool = False, level=''):
    machine_level(level, 'artefact')
    if not agent or not (step or read):
        print(f"checkpoint refused: {'-Agent' if not agent else '-Step'} missing{' (-Notes rides on a step: add -Step <the step it records>, e.g. -Step done)' if agent and notes else ''}")   # learny-11: 31 rc-2 calls passed -Notes alone
        print(f"usage: crafty.py checkpoint -Agent <id> [-Run <run>] -Step <{'|'.join(STEPS)}|<check id>> [-Evidence <sha|iid|url|result>] [-Item <task>] [-Next <step>] [-Dir <wt>] [-Leases <a,b>] [-Notes '<one line>'] [-Brief <handoff path>] | -Agent <id> -Read")
        return 2
    with contextlib.suppress(Exception):   # the inbox never fails the verb
        from crafty.lib.supervise_report import show_verb_inbox
        show_verb_inbox(['-Agent', agent])
    if not run and not read:
        run = f'adhoc-{slug(agent)}'
    step = step.lower() if step.lower() in STEPS else step   # -Step Done: the step words match lower case below; a check id keeps its case
    os.makedirs(osp.join(kit_path('agents'), slug(agent)), exist_ok=True)
    jf = checkpoint_file(agent, run, write=not read)
    mf = re.sub(r'\.json$', '.md', jf)
    if read:
        print(read_text(mf).rstrip('\r\n') if osp.exists(mf) else f"no checkpoint for {agent}{f' run {run}' if run else ''}")
        return 0
    c = read_json(jf)
    if not isinstance(c, dict) or (run and str(c.get('run') or '') != run):   # another run's: start over
        c = {'agent': agent, 'run': run, 'steps': [], 'worktrees': [], 'leases': []}
    c.setdefault('steps', [])
    own = osp.abspath(dir) if dir else ([r.get('dir') for r in c['steps'] if r.get('dir')] or [''])[-1]   # the last step's; an older slot may be another agent's now (next: a parameter here)
    wts = [own] if brief and own and osp.isdir(own) else []
    if dirty := [w for w in wts if _git(w, 'status', '--porcelain')[1]]:   # 22 handoffs left code uncommitted (tidy-17): the successor starts from the branch
        print(f"checkpoint refused: {dirty[0]} has uncommitted changes; a handoff commits them first: crafty.py wt commit -Dir {dirty[0]} -Message "
              f"'chore(wip): handoff at {step}', then this checkpoint again")
        return 1
    gap = _gap_hours(agent, c)
    s = {'step': step, 'evidence': evidence, 'item': item, 'at': kit_stamp('stored', clock.now(naive=True).astimezone())}
    if dir:
        dir = osp.abspath(dir)
        s['dir'] = dir
        s['head'] = _git(dir, 'rev-parse', '--short', 'HEAD')[1]
        c['worktrees'] = list(dict.fromkeys([w for w in list(c.get('worktrees') or []) + [dir] if w]))
    i = STEPS.index(step) if step in STEPS else -1
    c['steps'] = list(c['steps']) + [s]
    c['done'] = False
    c['updated'] = s['at']
    c['next'] = next or ('none' if step == 'done' else (STEPS[i + 1] if 0 <= i < len(STEPS) - 1 else ('' if i >= 0 else 'the next check')))
    if leases is not None:
        c['leases'] = split_list(leases)
    if notes:   # the agent's only free text: one line each
        at = clock.parse(s['at'], naive=True)
        c['notes'] = [n for n in list(c.get('notes') or []) + [f"{kit_stamp('display', at.astimezone())} {re.sub(r'\s+', ' ', notes)}"] if n]
    c['decisions'] = [d.get('id') for d in status.read_json_files(kit_path('decisions')) if d.get('agent') == agent and d.get('status') == 'pending']
    write_state(jf, c)
    row = work.caller(agent=agent, run=run)
    if not row and (r := work.caller(agent=agent, run=run, dir=dir)) and (agent == r.get('agent') or agent.split('-')[0] == r.get('type')):   # a reviewer or a step in the tree: not its unit
        row = r
    if w := work.note(row, step, evidence or s.get('head', ''), item, {'worktree': dir} if dir else None, c['next'] if next or step in STEPS else '', **({'half': notes} if notes else {})):
        print(w)
    if gap is not None:   # a handoff at the cap: censored
        cap = float(params.param('budget.stepHours') or 0)
        params.add_obs('budget.stepHours', gap, '', 'timeout' if brief and cap and gap >= 0.9 * cap else 'ok')
    rows = list(c['steps'])
    old = max(0, len(rows) - 8)
    nts = [n for n in (c.get('notes') or []) if n]
    nold = max(0, len(nts) - 6)
    data = {'agent': agent, 'run': str(c.get('run') or ''), 'next': str(c.get('next') or ''), 'updated': str(c.get('updated') or ''),   # formats/resume-brief.json
            'older': old if old else '', 'olderSteps': list(dict.fromkeys(str(r.get('step') or '') for r in rows[:old])),
            'steps': [{'at': markdown.md_cell(_row_at(r.get('at'))), 'step': markdown.md_cell(r.get('step')), 'item': markdown.md_cell(r.get('item')),
                       'evidence': markdown.md_cell(r.get('evidence')), 'head': markdown.md_cell(r.get('head'))} for r in rows[old:]],
            'worktrees': [str(w) for w in c.get('worktrees') or []], 'leases': [str(x) for x in c.get('leases') or []],
            'decisions': [str(x) for x in c.get('decisions') or []], 'notes': [str(n) for n in nts[nold:]], 'notesOld': bool(nold)}
    docs = markdown.format_doc(many=[{'kind': 'resume-brief', 'data': {'label': 'Checkpoint', **data}}]
                           + ([{'kind': 'resume-brief', 'data': {'label': 'Resume brief', **data}}] if brief else []))
    prev = read_text(mf) if osp.exists(mf) else ''   # hand-written text above the marker is kept
    own0 = prev.split(MARK)[0] if MARK in prev else ('' if re.match(r'^# Checkpoint: ', prev) else prev)
    write_atomic(mf, (f'{own0.rstrip()}\n\n' if own0.strip() else '') + f'{MARK}\n' + docs[0] + '\n')
    if brief:
        bold = read_text(brief) if osp.exists(brief) else ''
        # an existing brief without the marker is hand-written: never overwritten (an older generated one is still refreshed)
        bout = osp.splitext(brief)[0] + '.generated.md' if bold and MARK not in bold and not re.match(
            r'^# Resume brief: \S+ \(run `[^`]*`\)\r?\n\*\*Result:\*\* Next: ', bold) else brief
        own = bold.split(MARK)[0] if bout == brief and MARK in bold else ''
        write_atomic(bout, (f'{own.rstrip()}\n\n' if own.strip() else '') + f'{MARK}\n' + docs[1] + '\n')
        print(f"resume brief: {brief}{f' (hand-written: kept; checkpoint part in {bout})' if bout != brief else ''} (board leave -Handoff {brief})")
    print(f"checkpoint {agent}: {step} done -> next {c['next']} ({mf})")
    if dir and step != 'done' and no_push:   # a brief that forbids pushes: no origin wip/<branch> snapshot
        print(f'wip: no snapshot of {dir} (-NoPush): the work stays on this disk only')
    elif dir and step != 'done':   # the work leaves the disk at every step
        out = host.wip_snapshot(dir, f'checkpoint {step}')
        if out:
            print(out if isinstance(out, str) else '\n'.join(map(str, out)))
    elif dir:
        out = remove_wip_snapshot(dir, _git(dir, 'branch', '--show-current')[1], 'done')
        if out:
            print(out)
    return 0
