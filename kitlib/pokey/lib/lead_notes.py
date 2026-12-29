"""pokey lead-notes: tester Q&A log stored in lead-notes.md. Usage: verb `lead-notes add|show` (pokey.py VERBS).
Exit codes: 0 ok · 1 crash · 2 usage.
Sections: L11-53 lead-notes"""
import datetime as dt, os.path as osp, re
from typing import Literal

from _kit.cli import aliases
from _kit.locks import locked


# ---- lead-notes: one line each under "## Answers (newest last)"
@aliases(code=['Item'])
def lead_notes(action: Literal['add', 'show'] = '', *, run_dir, code='', text='', last: int = 5):
    """Add a '- HH:mm <code>: <text>' note or print existing prerequisite notes and latest answers for code."""
    nf = osp.join(run_dir, 'lead-notes.md')
    if not osp.exists(nf):
        if action == 'show' and osp.isdir(run_dir):   # a run with no notes is no error; a wrong -RunDir still is
            return f'no lead notes in {run_dir}'
        raise RuntimeError(f'no lead-notes.md in {run_dir} (pokey.py prepare writes it)')
    if action == 'show':
        with open(nf, encoding='utf-8-sig') as h:
            ln = h.read().splitlines()
        sec, ans, fix, out = '', [], [], []
        cx = rf'\b{re.escape(code)}\b' if code else '.'
        for x in ln:
            if m := re.match(r'^## (.+)', x):
                sec = m.group(1)
                continue
            if re.match(r'^\*\*Result:\*\*', x):
                out.append(x)
            elif sec.lower().startswith('prerequisites') and x.startswith('|') and (re.match(r'^\|\s*(Item|---)', x, re.I) or not code
                                                                                   or re.match(rf'^\|\s*{re.escape(code)}\s*\|', x, re.I)):
                out.append(x)
            elif not sec.lower().startswith(('prerequisites', 'left out')) and x.startswith('- '):   # add appends at the end, under any block
                if re.match(r'^- \S+ (ALL|\*):', x, re.I):
                    fix.append(x)
                elif re.search(cx, x, re.I):
                    ans.append(x)
            elif re.match(r'^DECISION \S+ ', x, re.I):   # every env fix and decision: never capped
                fix.append(x)
            elif sec.lower().startswith('env-fix') and re.search(cx, sec, re.I) and x.strip():
                fix.append(f'{sec} | {x}')
        if fix:
            out += ['## Env fixes, decisions, run-wide rules'] + fix
        if ans:
            out += [f'## Answers (newest {min(last, len(ans))} of {len(ans)})'] + ans[-last:]
        return out
    if not (code and text):
        raise RuntimeError('lead-notes add needs -Code <code> -Text <text>')
    with locked(nf):
        with open(nf, 'a', encoding='utf-8') as h:
            h.write(f"- {dt.datetime.now().strftime('%H:%M')} {code}: {re.sub(r'\s+', ' ', text)}\n")
    return f'noted {code} in {nf}'
