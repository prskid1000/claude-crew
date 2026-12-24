"""wake: wake rows, the coordinator's backstop relay to an idle agent (skills/crew/SKILL.md "Waits").
A wait verb that ends, a board msg and a decide answer append one row to <runtime>/work/wake/<agent>.<yyyymmdd>.jsonl; `bossy.py wake wait`
reads them.
Usage: from _kit import wake; wake.post(agent, source, rc, text). Exit codes: none (library)."""
import json, os, re, time
import os.path as osp

from . import log, paths

WAITS = ('crafty.py pipes', 'crafty.py tracker wait', 'bossy.py deploy watch', 'bossy.py land wait', 'envy.py wait', 'phoney.py acquire')


def wake_dir():
    return paths.kit_path('wake', create=True)


def post(agent, source, rc=None, text='', key='', quiet=False):
    """Append one row {at, ts, agent, source, rc, text[, key]} for agent (empty: the caller's -Agent / -Session / -Dir, KIT_AGENT, the board row
    claiming the cwd); no agent: no row. key: a board message's msg_key (wake wait marks it seen). quiet: shown with the next ring, ends no wait. Never raises: a wake row never fails the verb."""
    try:
        agent = agent or ((log.CALL.get('who') or {}).get('agent')) or log.who({'dir': os.getcwd()}).get('agent') or os.environ.get('CLAUDE_AGENT', '')
        if not re.fullmatch(r'[\w.-]{1,80}', str(agent or '')):
            return ''
        f = osp.join(wake_dir(), f'{agent}.{time.strftime("%Y%m%d")}.jsonl')   # a file a day: cleanup drops it (keep.wake)
        row = {'at': paths.kit_stamp(), 'ts': round(time.time(), 3), 'agent': agent, 'source': source, 'rc': rc, 'text': str(text or '')[:300], **({'key': key} if key else {}), **({'quiet': True} if quiet else {})}
        log.append_line(f, (json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8'))
        return agent
    except Exception:
        return ''


def post_verb(script, verb, rc):
    """cli.run_verb's end: a wait verb (WAITS) writes its row; any other verb nothing."""
    name = f'{script} {verb}'.lower()
    if name in WAITS:
        post('', name, rc)
