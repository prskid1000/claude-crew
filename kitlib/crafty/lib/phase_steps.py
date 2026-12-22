"""crafty phase: the user's own steps at a phase boundary (steps.custom.<phase>.pre|post, owner 2026-12-08) and the flow version in use.
  python -X utf8 <kit>/kitlib/crafty/crafty.py phase run -Phase <code|local|review|merge> -When <pre|post> [-Dir <wt>] [-Task <id>]
  python -X utf8 <kit>/kitlib/crafty/crafty.py phase show   # steps.dev.localPerson / reviewPerson, steps.dev.tests and every custom step
Inputs: steps.custom (a list of {name, run: a command (bounded, in -Dir; env KIT_TASK, KIT_DIR; {task} {dir} filled when plain) | skill: a step the agent does, blocking}).
Outputs: one line per step `PHASE-STEP <phase>.<when> <name> PASS|FAIL|DO <text>`, one calls-log line (event custom-step) each.
Exit codes: 0 ok (none set too) · 1 a blocking step failed · 2 usage.
"""
import os, os.path as osp, re, subprocess
from typing import Literal

from _kit import params
from _kit.config import setting
from _kit.log import write_log

PHASES = ('code', 'local', 'review', 'merge')   # the phases buildy calls; deploy (opsy) and test (testy): next
PLAIN = re.compile(r'[\w.:/\\-]*')   # a {task} / {dir} value safe as command text in sh and cmd.exe


def steps_for(phase, when, custom=None):
    """The steps.custom list at <phase>.<when>; a bad entry -> {name, bad: why}."""
    from _kit.steps import step
    c = custom if custom is not None else step('steps.custom') or {}
    got = ((c.get(phase) or {}) if isinstance(c, dict) else {}).get(when) or []
    out = []
    for i, s in enumerate(got if isinstance(got, list) else [got]):
        if not isinstance(s, dict) or not (s.get('run') or s.get('skill')) or (s.get('run') and s.get('skill')):
            out.append({'name': f'#{i + 1}', 'bad': 'needs {name, run | skill, blocking}', 'blocking': True})
        else:
            out.append({'name': str(s.get('name') or f'#{i + 1}'), 'run': s.get('run'), 'skill': s.get('skill'), 'blocking': s.get('blocking', True) is not False})
    return out


def run_step(s, wd, task, runner=None):
    """-> (state PASS | FAIL | DO, text)."""
    if s.get('bad'):
        return 'FAIL', s['bad']
    if s.get('skill'):
        return 'DO', str(s['skill']).replace('{task}', task)
    # env vars carry any value; {task} {dir} take only plain ones (cmd.exe expands %VAR% before it parses & | >, so no quoting is safe)
    cmd = str(s['run'])
    for ph, val in (('{task}', task), ('{dir}', wd)):
        if ph in cmd and not PLAIN.fullmatch(val):
            return 'FAIL', f'{ph} {val!r} holds shell characters: use the env var {"KIT_TASK" if ph == "{task}" else "KIT_DIR"}'
        cmd = cmd.replace(ph, val)
    env, cap = {**os.environ, 'KIT_TASK': task, 'KIT_DIR': wd}, params.num('check.customStepSec')
    try:
        r = (runner or subprocess.run)(cmd, shell=True, cwd=wd or None, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=cap)
    except subprocess.TimeoutExpired:
        return 'FAIL', f'timed out after {cap:g} s (check.customStepSec)'
    last = ((r.stdout or '') + (r.stderr or '')).strip().splitlines()[-1:] or ['']
    return ('PASS' if r.returncode == 0 else 'FAIL'), f'exit {r.returncode}: {last[0][:200]}'


def phase(action: Literal['run', 'show'], *, phase='', when='', dir='', task=''):
    """crafty.py phase run | show."""
    if action == 'show':
        from crafty.lib.process_gates import get_step
        print(f'person steps: local {get_step("steps.dev.localPerson")}, review {get_step("steps.dev.reviewPerson")} · tests: {get_step("steps.dev.tests")}')
        for p in PHASES:
            for w in ('pre', 'post'):
                for s in steps_for(p, w):
                    print(f'{p}.{w}: {s["name"]} ({s.get("bad") or ("run " + str(s["run"]) if s.get("run") else "skill")}{"" if s["blocking"] else ", not blocking"})')
        return 0
    if phase not in PHASES or when not in ('pre', 'post') or (dir and not osp.isdir(dir)):
        print(f'usage: crafty.py phase run -Phase <{"|".join(PHASES)}> -When <pre|post> [-Dir <wt>] [-Task <id>]')
        return 2
    rc = 0
    for s in steps_for(phase, when):
        state, text = run_step(s, dir, task)
        print(f'PHASE-STEP {phase}.{when} {s["name"]} {state} {text}')
        write_log('calls', 'custom-step', {'phase': f'{phase}.{when}', 'name': s['name'], 'state': state, 'text': text, 'task': task, 'blocking': s['blocking']})
        if state == 'FAIL' and s['blocking']:
            rc = 1
    return rc
