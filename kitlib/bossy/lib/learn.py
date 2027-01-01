"""learn: record and inspect signals (the learning log). Lessons are notes: kitbag.py note save | bump | retire | find.
-Show; kitty's tools -Stats and -Fixed <text> -Ref <sha>: the one open signal with that exact text (or the only one holding it) is fixed in kit.
Usage: bossy.py learn -Skill <s> -Kind <k> -Text <t> [-Ref <id>] | -Show [-Last] | -Stats | -Skill <s> -Fixed <text> -Ref <sha> | -Fixed <g-id> -Ref <sha> (a learny ledger group).
Exit codes: 0 ok · 1 -Fixed matched no open signal or more than one (listed) · 2 usage.
Sections: L13-32 record · L35-79 admin · L82-113 verb"""
import json, re
import os.path as osp

from _kit import cli, jsonio, log, paths
from bossy.lib import util


# ---- record: signal lines
KINDS = 'friction | failure | defect-missed | false-positive | rule-violation | stale-env | flaky | idea | win | cost | observed'   # cost: a token / time waste with its size; observed: a person's habit -> the practice store (practice.mine evidence)
KIND_FOR = {'surprise': 'friction', 'deviation': 'friction', 'sink': 'cost', 'time-sink': 'cost', 'slow': 'cost', 'waste': 'cost', 'error': 'failure', 'bug': 'failure', 'success': 'win', 'lesson': 'idea', 'gotcha': 'friction', 'trap': 'friction', 'fix': 'friction', 'finding': 'friction', 'gap': 'friction'}   # words agents guessed (crew "Learn" names events)


def _signals(f):
    out = []
    for line in (jsonio.read_text(f) or '').replace('\r', '').split('\n') if osp.exists(f) else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _show(last):
    for s in _signals(paths.kit_path('signals', create=True))[-last:] if last > 0 else []:
        at = util.parse_at(s.get('at'))
        ref = f" [{s['ref']}]" if s.get('ref') else ''
        print(f"{at.astimezone().strftime('%Y-%m-%d %H:%M') if at else '':16} {str(s.get('skill') or ''):<13} {str(s.get('kind') or ''):<15} {s.get('text')}{ref}")


# ---- admin: kitty's signal tools
def _retro_since():
    m = paths.kit_path('last-retro')
    return util.parse_at((jsonio.read_text(m) or '').strip()) if osp.exists(m) else None


def _stats(f):
    since = _retro_since()
    al = [s for s in _signals(f) if s.get('kind') != 'retired' and (since is None or (util.parse_at(s.get('at')) or since) > since)]
    print(f"signals since last retro ({since.astimezone().strftime('%Y-%m-%d %H:%M') if since else 'never'}): {len(al)}")
    groups = {}
    for s in al:
        k = f"{s.get('skill')}, {s.get('kind')}"
        groups[k] = groups.get(k, 0) + 1
    for k, n in sorted(groups.items(), key=lambda kv: -kv[1]):
        print(f'  {n:>3}  {k}')


def fix_signals(f, skill, words, ref):
    """learn -Skill <s> -Fixed <text> -Ref <sha>: a retired row for the one open signal of <s> matching <text> (learny prep: kit-fixed; seen later: regression).
    -Fixed <g-id> (a learny digest's group id): that ledger group fixed, any skill."""
    if re.fullmatch(r'g-[0-9a-f]{8}', words):
        from bossy.lib import outcomes
        ok = outcomes.ledger_fix(words, ref)
        print(f'ledger group {words} fixed in kit ({ref})' if ok else f'-Fixed {words}: no such ledger group (the learny digest names them)')
        return 0 if ok else 1
    if not skill:
        print('need -Skill <skill> with -Fixed <text> -Ref <sha>')
        return 2
    sig = _signals(f)
    last = lambda rows: {str(s.get('text')): str(s.get('at') or '') for s in sorted(rows, key=lambda s: str(s.get('at') or ''))}
    done = last(s for s in sig if s.get('kind') == 'retired')
    open_ = sorted(t for t, at in last(s for s in sig if s.get('skill') == skill and s.get('kind') != 'retired').items() if t not in done or at > done[t])   # seen again after its fix: open again
    hit = [t for t in open_ if t == words] or [t for t in open_ if words in t]   # exact text first, else one substring match
    if not hit:
        print(f'-Fixed -Ref: no open {skill} signal holds "{words}" (learn -Show lists them)')
        return 1
    ls = '\n'.join(f'  {t[:100]}' for t in hit)
    if len(hit) > 1:   # loose words would retire unrelated signals
        print(f'-Fixed -Ref: "{words}" is in {len(hit)} {skill} signals; pass one whole signal text, once per signal:\n{ls}')
        return 1
    for t in hit:   # the log's own time: later than the signals it retires
        log.write_log('signals', '', {'skill': skill, 'kind': 'retired', 'text': t, 'ref': f'fixed {ref}', 'source': 'learn'})
    print(f'{len(hit)} {skill} signal(s) marked fixed in kit ({ref}):\n{ls}')
    return 0


# ---- verb: bossy.py learn
def learn(*, skill='', kind='', text='', ref='', source='agent', show=False, last: int = 30, stats=False, fixed='', level=''):
    """Record or query signals (`bossy.py learn`); lessons live in the notes store (`kitbag.py note`)."""
    cli.machine_level(level, 'log')
    f = paths.kit_path('signals', create=True)
    if fixed:
        if not ref:
            print('learn: -Fixed <text> needs -Ref <sha> (it marks signals; a note: kitbag.py note retire <id> --why "fixed in kit <sha>")')
            return 2
        return fix_signals(f, skill, fixed, ref)
    if stats:
        return _stats(f)
    if show:
        return _show(last)
    if kind.lower() == 'decision':
        raise cli.Stop("learn: a decision is a note, not a signal: kitbag.py note save '<fact>' --kind decision")
    kind = KIND_FOR.get(kind.lower(), kind)   # the last line names the kind recorded
    if kind and kind not in KINDS.split(' | '):
        raise cli.Stop(f"learn: -Kind '{kind}' is not a kind; kinds: {KINDS}")   # Stop: the call log keeps the reason
    if not (skill and kind and text):
        print(f'need -Skill -Kind -Text (Kind: {KINDS}; or -Show; kit-admin: -Stats, -Fixed -Ref; lessons: kitbag.py note)')
        print('friction: a surprise or workaround · cost: a time or token sink, with its size · observed: a person\'s habit only you saw · a failure code can prevent: name the kit fix in -Text')
        return 2
    if len(text) > (cap := int(util.fparam('learn.maxTextChars'))):
        raise cli.Stop(f'learn: -Text is {len(text)} chars, the limit is {cap} (cut {len(text) - cap}+): keep what happened + what fixed it in one line; drop ids, paths, examples and a second cause')
    if kind == 'observed':   # practice evidence (plan C4), never a retro signal: the practice store, not the signals log
        from bossy.lib import practice_capture
        practice_capture.append('observed', {'at': paths.kit_stamp(), 'skill': skill, 'text': log.mask(text), 'ref': ref})
    else:
        log.write_log('signals', '', {'skill': skill, 'kind': kind, 'text': text, 'ref': ref, 'source': source})
    print(f'recorded ({skill}/{kind})')
    return 0
