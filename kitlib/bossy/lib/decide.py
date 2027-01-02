"""decide: owner decision pauses and standing rules management (actions: ask, list, answer, wait,
watch, record, check, publish, rules. Records: <runtime>/decisions/<id>.json (schemaVersion 2), each write logged to decisions-log.
Usage: bossy.py decide <action> [flags] (bossy SKILL.md). Exit codes: 0 ok · 1 not answered / no word / no such decision / REFUSED · 2 usage.
Sections: L22-199 helpers · L202-334 ask · L337-415 list · L418-557 answer · L560-590 wait · L593-829 record · L832-1053 check ·
  L1056-1111 verb"""
import contextlib, datetime, functools, io, os, re, sys
import os.path as osp
from typing import Literal

from _kit import cli, clock, config, decisions, host, jsonio, locks, log, paths
from bossy.lib import util

GATES = ('deploy', 'merge', 'premerge', 'close', 'rollback', 'secret', 'data', 'scope', 'proof', 'plan', 'other')
# who checks a recorded word, printed by record: one owner yes was recorded 3 times under secret / deploy (dec-set-website-4..6)
CONSUMERS = {'deploy': " (opsy step 1; env config: the deployed-env guard, KIT_DECISION=<id> on a command naming the item; record env config as its own word, its question naming the change)",
             'secret': " (opsy: a secret store move only; env vars or env options are gate deploy, the guard refuses this word)",
             'scope': " (wt commit -ScopeOk <id>, devtools.py mr --scope-ok <id>: file it on the branch or its task id, a word on an MR its task does not track counts only at devtools.py merge / precheck; a decide answer gives a word only to the ask `May <branch> edit <full path>, ..?` answered with a plain yes)",
             'other': " (a behaviour answer with -Task, always counted; an ask worded waive / scope / merge / start / close is not:spec write with a change line naming this id, or decide nospec -Id <id> -Rationale <why>; PROOF and revy read it)",
             'proof': " (devtools.py finish / precheck PROOF; buildy local-test waiver: the area's task, branch, MR or run)"}


# ---- helpers: records, notes, publish
def _crew_rx():
    from bossy.lib.kit_admin import crew_rx
    return crew_rx()


def _get(d, i):
    return jsonio.read_json(osp.join(d, f'{i}.json')) if i else None


def _save(d, o):
    """$save: scope keys, locked write (v2), the decisions-log line (no at / schemaVersion / updated / holder)."""
    from bossy.lib import outcomes
    outcomes.add_scope_keys(o)
    f = osp.join(d, f"{o['id']}.json")
    with locks.locked(f):
        jsonio.write_state(f, o, 2)
    log.write_log('decisions-log', o.get('status', ''), {k: v for k, v in o.items() if k not in ('at', 'schemaVersion', 'updated', 'holder')})


def contracts_name(file):
    """<brief>.md.contracts.md (a guessed name) -> <brief>.contracts.md, the file render writes (board join reads it too)."""
    s = str(file or '')
    return s[:-len('.md.contracts.md')] + '.contracts.md' if s.endswith('.md.contracts.md') else file


def contracts_path(file):
    """contracts_name; the guessed file's blocks move over once (one caller wins the rename; a failed move never fails the ask)."""
    new = contracts_name(file)
    if new == file:
        return file
    claim = f'{file}.{os.getpid()}.moving'
    try:
        os.replace(file, claim)
    except OSError:
        return new
    try:
        with open(claim, encoding='utf-8') as fh:
            old = fh.read()
        with open(new, 'a+', encoding='utf-8') as fh:
            fh.seek(0, 2)
            fh.write(('\n' if fh.tell() and not old.startswith('\n') else '') + old)
        os.remove(claim)
    except OSError:
        pass   # the claim file keeps the blocks
    return new


def _note(file, text):
    # a bare name ('none' for no contracts file) wrote a stray file into the caller's cwd (.state/none): a path with a folder only
    file = contracts_path(file)
    if file and osp.dirname(file) and osp.basename(file).lower() not in ('none', 'null', 'undefined') and osp.isdir(osp.dirname(file)):
        with open(file, 'a', encoding='utf-8') as fh:
            fh.write(f'\n{text}\n')


def _pub(t, named, no_publish, link):
    from bossy.lib import outcomes
    if t and not no_publish and (named or osp.exists(paths.task_file(t))):
        try:
            outcomes.publish_decisions(t, link)
        except Exception as e:
            print(f'WARNING: Decisions checklist of {t} not updated (decide publish -Task {t} retries): {e}', file=sys.stderr)


LIST_MAX = 20   # decide list: answered decisions shown (newest); the rest is one count line
ROW_MAX = 240   # decide list: chars of a row's question / answer / rationale; decide show <id> prints it whole (2.5k-char rows: 6k-token lists, usage -Context 12-21)


def _text(x):
    return '\n'.join(x) if isinstance(x, (list, tuple)) else str(x or '')


def option_parts(options):
    """-Options values -> one per option: several values stay whole (a label keeps its commas); one value ("A: ..","B: .." from a
    shell) splits only before '<key>:'."""
    vals = [str(o) for o in options or [] if str(o).strip()]
    return [p.strip() for o in vals for p in (re.split(r',(?=\s*[A-Za-z0-9]+\s*:)', o) if len(vals) == 1 else [o]) if p.strip()]


def item_keys(xs, tasks=None):
    """An item's task id, branch and MR refs (lowercase): a scope word on one counts for all (a branch names its task tag,
    tracking maps a task to its MRs); tasks: read_tracking()['tasks'], read here when None."""
    rx, keys = util.task_tag_rx(), set()
    for x in (str(v or '').strip() for v in xs or []):
        if not x:
            continue
        keys |= {x.lower(), util.mr_ref(x).lower()}
        m = re.search(rx, x) if rx else None
        if m:
            keys.add(str(m.groupdict().get('id') or m.group(0)).lower())
    tasks = (jsonio.read_tracking().get('tasks') or {}) if tasks is None else tasks
    owners = {}   # an MR leads to its task only when one task tracks it (182 MRs sit under 2 tasks: never a hop to the other)
    for t, tr in tasks.items():
        for mr in ((tr or {}).get('mrs') or []):
            owners.setdefault(str(mr).lower(), set()).add(str(t).lower())
    named = {str(t).lower() for t in tasks if str(t).lower() in keys}
    keys |= {next(iter(o)) for mr, o in owners.items() if mr in keys and len(o) == 1}
    return keys | {str(mr).lower() for t, tr in tasks.items() if str(t).lower() in named for mr in ((tr or {}).get('mrs') or [])}


SCOPE_ASK_GATES = ('', 'other')   # never a deploy, merge, secret, rollback, close or data word
SCOPE_Q = re.compile(r'(?i)\s*may (\S+) (?:also )?(?:edit|change) (\S+(?:(?:, and | and |, )\S+)*)\?\s*')   # the one question form
PLAIN_YES = r'(?i)\W*(?:yes|yep|yeah|ok|okay|approved?)(?:,? (?:edit|allow|include|widen|approve|add|change) (?:it|them|that))?(?: ?\(recommended\))?\W*'
NOT_PLAIN = r'(?i)\b(revert|undo|drop|remove|split|separate|only|except|without|but|not|no|never|keep|hold|later|if|until|unless)\b'


def scope_form(branch, files):
    """The one question whose plain yes is a scope word (the refusals print it)."""
    return f"May {branch} edit {', '.join(f.replace(chr(92), '/') for f in files)}?"


def asked_files(rec):
    """(branch or task, {files}) of an ask of the form scope_form prints; ('', set()) for any other question."""
    m = SCOPE_Q.fullmatch(str(rec.get('ask') or rec.get('question') or '').replace('\\', '/'))   # the bare ask, never its Today context
    return (m[1], set(re.split(r', and |, | and ', m[2]))) if m else ('', set())


def plain_yes(ans, opts):
    """An answer that is a plain yes: the picked option's label when the ask had options, its description with no condition."""
    ans, opts = str(ans or '').strip(), [o for o in opts or [] if isinstance(o, dict)]
    bare = lambda s: re.sub(r'(?i)\s*\(recommended\)$', '', str(s or '').strip().rstrip('.:')).lower()
    said = bare(ans)
    pick = next((o for o in opts if said.rstrip(')') in (bare(o.get('key')), bare(o.get('label'))) or said == bare(o.get('label'))), None)
    if not pick and (m := re.fullmatch(r'(\w+)\s*:\s*(.+)', said)):   # the question box's own text '<key>: <label> (Recommended)', or 'A: yes'
        pick = next((o for o in opts if bare(o.get('key')) == m[1] and (m[2] == bare(o.get('label')) or re.fullmatch(PLAIN_YES, m[2]))), None)
    if (opts and not pick) or (pick and re.search(NOT_PLAIN, str(pick.get('description') or ''))):
        return False
    return bool(re.fullmatch(PLAIN_YES, str(pick.get('label') or '') if pick else ans))


def run_yes(d):
    """A decision answered with a yes to a run: a plain yes, or, without options, 'yes, run it' / 'yes please' / 'yes, go ahead'."""
    ans, opts = d.get('answer'), d.get('options')
    return plain_yes(ans, opts) or not opts and bool(re.fullmatch(r"(?i)\W*(?:yes|yep|ok|okay)(?:,? (?:please|go ahead|(?:please )?run (?:it|them|the full (?:suite|run))(?: now)?))\W*", str(ans or '')))


def names(named, refs, tasks=None):
    """True when an ask's branch-or-task word names one of refs (branch, MR, task); a sibling branch of a branch is another."""
    if not named:
        return False
    keys, rx = item_keys(refs, tasks), util.task_tag_rx()
    task = any(rx and re.fullmatch(rx, str(r)) for r in refs if r)
    return (named.lower() in keys or bool(rx and (re.fullmatch(rx, named) or task) and item_keys([named], {}) & keys))


def scope_asked(rec, branch, files, tasks=None):
    """Which of `files` an owner answer to an ask of the form scope_form names for this branch or task (none: no such ask)."""
    if not (branch and files and str(rec.get('by') or '').lower() == 'owner' and rec.get('kind') != 'envfix'):
        return set()
    named, asked = asked_files(rec)
    if not names(named, [branch], tasks):   # this branch, MR or task
        return set()
    return asked & {f.replace('\\', '/') for f in files}


def askuser_word(records, branch, files):
    """The record that is the owner's scope word for all of `files` (owner 2026-12-26), else None. The newest such ask that names any
    of them decides, whatever its source or gate, so a later No beats an earlier yes; the word itself is a question-box answer, a plain
    yes naming every file by its full path."""
    tasks = jsonio.read_tracking()['tasks'] if branch and files else {}   # once: 1,000 task files
    asked = [r for r in records if scope_asked(r, branch, files, tasks)]
    new = max(asked, key=lambda r: str(r.get('answeredAt') or ''), default=None)
    if new is None or new.get('source') != 'askuser' or str(new.get('gate') or '') not in SCOPE_ASK_GATES or len(scope_asked(new, branch, files, tasks)) != len(set(files)):
        return None
    return new if plain_yes(new.get('answer'), new.get('options')) else None


def _rec_keys(rec):
    """The record's own keys, never widened: only the asked side follows tracking."""
    return item_keys([rec.get('item'), rec.get('task'), *(rec.get('mrs') or []), *(rec.get('branches') or [])], {})


def _track_decision(task, did):
    def ch(t):
        if t['tasks'].get(task):
            t['tasks'][task]['decisions'] = list(dict.fromkeys(list(t['tasks'][task].get('decisions') or []) + [did]))
    jsonio.update_tracking(ch)


# ---- ask: a pending decision (or ENV-FIX); a standing rule may answer it at once
REPEAT_NEVER = ('deploy', 'merge', 'premerge', 'close', 'rollback', 'secret', 'data', 'plan')   # the state moves between asks: a fresh word each time
_bare = lambda s: re.sub(r'\s+', ' ', str(s or '')).strip().lower()


def _rule_ended(rec):
    """The standing rule that gave this answer when the owner took it back or rejected it since, else ''."""
    if rec.get('source') != 'rule':
        return ''
    from bossy.lib import outcomes
    rid = str(rec.get('by') or '').removeprefix('standing rule ')
    return next((rid for r in outcomes.read_standing_rules() if r.get('id') == rid and r.get('status') in ('revoked', 'rejected')), '')


def _wake_askers(o, text):
    """The asker of a decision and every agent whose same ask joined it."""
    from _kit import wake
    for name in dict.fromkeys([str(o.get('agent') or 'coordinator'), *(o.get('also') or [])]):
        wake.post(name, 'decide-answer', None, text)


def _repeat(d, q, task, item, gate, run=''):
    """An earlier ask of the same run on the same item: the same question answered (its answer stands; a rule's only while the rule is in force) or pending, or a
    pending scope ask in free words (one per area, the files joined); None = ask anew. A question of the form scope_form stays its own: joined, his plain yes
    would name no file, or one he was not shown. A resumed run re-asked answered questions (33 NO-WORD waits).
    Item ids (agent ids such as A) recur across runs and tasks: the run and, when both have one, the task must match too."""
    if gate in REPEAT_NEVER:
        return None
    same = lambda o: (not run or o.get('run') == run) and ((o.get('task') == task and not (item and o.get('item') not in ('', None, item))) if task and o.get('task') else bool(item and o.get('item') == item))
    for o in reversed(decisions.records(d)):
        if o.get('kind') == 'envfix' or o.get('gate') in REPEAT_NEVER or not same(o):
            continue
        if _bare(o.get('ask') or o.get('question')) == _bare(q) and o.get('status') in ('answered', 'pending') and not _rule_ended(o):
            return o
        if gate == 'scope' and o.get('gate') == 'scope' and o.get('status') == 'pending' and not (asked_files({'ask': q})[1] or asked_files(o)[1]):
            return o
    return None


def _repeat_say(d, o, q, mrs=(), no_publish=False, agent=''):
    """Print the earlier ask's state; a new scope question joins the pending one (record, contracts note, tracker list), so the
    owner's one answer covers only files the owner was shown."""
    if o.get('status') == 'answered':
        print(f"DECISION {o['id']} ANSWERED by {o.get('by') or '?'} (the same ask, asked before): {o.get('answer')}. Wait: bossy.py decide wait -Id {o['id']}")
        return 0
    if agent and agent not in (o.get('agent'), *(o.get('also') or [])):   # the answer wakes it too
        o['also'] = [*(o.get('also') or []), agent]
        _save(d, o)
    if _bare(q) not in _bare(o.get('ask') or o.get('question')):
        o.update(question=f"{o.get('question')} Also: {q}", ask=f"{o.get('ask') or ''} Also: {q}".strip(),
                 mrs=list(dict.fromkeys(list(o.get('mrs') or []) + [util.mr_ref(m) for m in mrs])))
        _save(d, o)
        _note(o.get('contracts'), f"DECISION {o['id']} also covers: {q}")
        _pub(str(o.get('task') or ''), False, no_publish, '')
    print(f"DECISION {o['id']} pending (asked before; one ask per item): item {o.get('item')} stops. Wait: bossy.py decide wait -Id {o['id']}")
    return 0


def _ask(d, a):
    if not (a['agent'] and a['question']):
        print('usage: decide ask -Run <run> -Agent <id> -Item <item> -Context "today: <what happens now>" -Question "<q>" -Options "A: <label> — <its effect>" "B: .." -Recommend A [-Fyi] [-Contracts <file>]')
        return 2
    parts = option_parts(a['options'])
    opts = decisions.choices(parts, a['recommend'])
    if len(opts) > 4:
        print(f"REFUSED decide ask: {len(opts)} options, the owner's question box shows four: drop or merge some")
        return 1
    if a['kind'] == 'envfix' and a['gate']:
        print('REFUSED decide ask: an ENV-FIX is work for the fixer, no yes: it takes no -Gate. A yes: decide ask -Gate <gate> without -Kind envfix')
        return 1
    from bossy.lib import outcomes
    gap = outcomes.ask_gap(a['kind'], a['context'], a['question'], opts, a['recommend'], ' '.join(a['options']), a['diagnostic'], d)
    if gap:
        util.emit(gap)
        return 1
    q = a['question'] + (f" (checked: {a['diagnostic']})" if a['diagnostic'] else '')
    ctx = re.sub(r'^today\s*:\s*', '', a['context'].strip(), flags=re.I).rstrip('.') if a['context'] else ''
    shown = (f'Today: {ctx}. ' if a['context'] else '') + q.strip() + (f" Not sure? The default is {a['recommend']}." if a['kind'] == 'decision' and a['recommend'] and not a['fyi'] else '')
    task = util.norm_task(a['task']) if a['task'] else (util.norm_task(a['item']) if a['item'] and util.norm_task(a['item']) else '')
    if a['kind'] != 'envfix' and (prev := _repeat(d, q, task, a['item'], a['gate'], a['run'])):
        return _repeat_say(d, prev, q, config.split_list(a['mrs']), a['no_publish'], a['agent'])
    from crafty.lib import task_items
    o = {'id': task_items.new_name('envfix' if a['kind'] == 'envfix' else 'dec', q, d, cap=16), 'kind': a['kind'], 'run': a['run'],
         'agent': a['agent'], 'item': a['item'], 'question': q, 'options': opts, 'recommend': a['recommend'], 'blocking': not a['fyi'],
         'contracts': contracts_path(a['contracts']), 'status': 'pending', 'at': paths.kit_stamp(), 'task': task, 'mrs': [util.mr_ref(m) for m in config.split_list(a['mrs'])],
         'commit': a['commit'], 'parentId': a['parent_id'], 'gate': a['gate'] if a['gate'] in GATES else None, 'askedBy': decisions.caller()}
    sr = outcomes.standing_rule_answer(dict(o), a['rule'], a['context'])
    if sr:
        o.update(status='answered', answer=sr[0], by=f'standing rule {sr[1]}', source='rule', answeredAt=o['at'])
    o['question'], o['ask'] = shown, q   # standing rules match the bare ask
    _save(d, o)
    if task:
        _track_decision(task, o['id'])
    if not sr:   # the coordinator's wake wait brings the ask (bossy SKILL E1, E4)
        from _kit import wake
        wake.post('coordinator', 'decide-ask', None, f"{o['id']} ({a['agent'] or '?'}): {q[:120]}")
    if a['kind'] == 'envfix':
        _note(a['contracts'], f"## ENV-FIX NEEDED {o['id']} ({a['agent']}, item {a['item']}){f' [Task: {task}]' if task else ''}\n{q}\nDone: pending (the coordinator appends it below)")
        print(f"ENV-FIX {o['id']} pending: the coordinator fixes the local env; item {a['item']} waits. Wait: bossy.py decide wait -Id {o['id']}")
        return 0
    if sr:
        _note(a['contracts'], f"DECISION {o['id']} ANSWERED by standing rule {sr[1]}: {sr[0]}")
        print(f"DECISION {o['id']} ANSWERED by standing rule {sr[1]}: {sr[0]} (the owner revokes: decide rules -Revoke {sr[1]}). Wait: bossy.py decide wait -Id {o['id']}")
        _pub(task, False, a['no_publish'], a['link'])
        return 0
    txt = _text(decisions.decision_text(o))
    from _kit import os_
    os_.prose_check('decision-request', txt)
    _note(a['contracts'], txt)
    for ln in outcomes.guidance_lines({**o, 'question': q}, a['context']):
        print(ln)
    it = a['item']
    if note := _yes_gap(q, a['gate'], a['item']):
        print(note)
    print(f"DECISION {o['id']} pending: {f'FYI, item {it} goes on' if a['fyi'] else f'item {it} stops (needs decision); continue your other items'}. Wait: bossy.py decide wait -Id {o['id']}")
    _pub(task, False, a['no_publish'], a['link'])   # its open item; the DECISION line stays last
    return 0


def _yes_gap(q, gate, item):
    """A merge / deploy question whose bare yes will not be a go, said at ask time with the wording that counts; '' for any other."""
    from bossy.lib.deploy_supervise import asks_now, option_item
    gs = [gate] if gate else [] if re.match(r'(?i)\W*(which|how|what|why|where|when)\b', q) else \
        [(m[1] or 'rollback').lower() for m in re.finditer(r'(?i)\b(?:(deploy|merge)\b|roll(?:ing)?\b(?! out).{0,60}?\bback\b|rollback\b)', q)]
    g = gs[0] if len(set(gs)) == 1 else ''   # two actions named: which one is asked is a guess, so no note
    if g not in WORD_GATES or not item or asks_now(q, g, item):
        return ''
    return f'NOTE a bare yes to this wording is no {g} go. If one is meant, ask instead: "{_ask_form(g, item, option_item)[1]}"'


def _ask_form(g, item, option_item):
    do = {'rollback': 'Roll back', 'deploy': 'Deploy'}.get(g, 'Merge')
    return do.lower(), f'Change <the option> on {item} now?' if g == 'deploy' and option_item(item) else f'{do} {item} now?'


# ---- list: all, -Pending, -Ask (the AskUserQuestion payload), -Fyi
def _merge_ask_moot(o, state):
    """A merge / hold ask (each option merges, holds or waits; no deploy) whose MRs (mrs, MR links in item) are all merged or closed:
    nothing left to decide (dec-still-21). state(ref) -> the MR's host state."""
    q = str(o.get('ask') or o.get('question') or '')
    labels = [str(x.get('label') if isinstance(x, dict) else x) for x in o.get('options') or []]
    if o.get('gate') not in (None, '', 'merge', 'premerge') or re.search(r'(?i)\bdeploy', f'{q} {labels}') or not re.search(r'(?i)\b(merge|hold)\b', q) \
            or not labels or [x for x in labels if not re.match(r'(?i)\s*(?:[A-Z]\s*:\s*)?(merge|hold|wait|keep|close)\b', x)]:
        return False
    refs = list(dict.fromkeys(util.mr_ref(m) for m in list(o.get('mrs') or []) + re.findall(rf'(?i)\S+/{host.MR_SEG_RX}/\d+|[\w.-]+![0-9]+', str(o.get('item') or ''))))
    return bool(refs) and all(state(r) in ('merged', 'closed') for r in refs)


def _list(d, a):
    al = [o for o in decisions.records(d) if not (a['pending'] or a['ask'] or a['fyi']) or o.get('status') == 'pending']
    if a['id']:   # list / show -Id <id>: that decision only
        al = [o for o in al if o.get('id') == a['id']]
        if not al:
            print(f"no decision {a['id']}")
            return 1
    for k in ('run', 'item', 'task'):   # each was ignored: decide list -Run printed all 588 KB (supervise ACT 2026-12-21)
        if a[k]:
            want = util.norm_task(a[k]) if k == 'task' else str(a[k])
            if not want:
                print(f'usage: decide list -Task <task id> ({a[k]!r} is no task id)')
                return 2
            al = [o for o in al if str(o.get(k) or '') == want]
    older = 0
    if not (a['id'] or a['json'] or a['ask'] or a['fyi'] or a['run'] or a['item'] or a['task']):   # the log: every pending + the newest answered
        done = [i for i, o in enumerate(al) if o.get('status') != 'pending']
        older = max(0, len(done) - LIST_MAX)
        cut = set(done[:older])
        al = [o for i, o in enumerate(al) if i not in cut]
    if a['ask'] or a['fyi']:
        al = [o for o in al if o.get('kind') != 'envfix' and (o.get('blocking') is False) == bool(a['fyi'])]
    if a['ask']:
        from bossy.lib.track import _Track
        seen = {}   # one host call per MR
        moot = [o for o in al if _merge_ask_moot(o, lambda r: seen[r] if r in seen else seen.setdefault(r, _Track._mr_state(r)))]
        if moot:
            print(f"left out: {', '.join(o['id'] for o in moot)} (merge asks whose MRs are all merged or closed)", file=sys.stderr)
            al = [o for o in al if o not in moot]
        for o in [o for o in al if o.get('units')]:
            print(f"left out: {o['id']} (the crash ask: bossy.py start -Ask {o['id']} prints it)", file=sys.stderr)
        al = [o for o in al if not o.get('units')]
        if a['json']:
            print(jsonio.dumps(decisions.ask_payload(al, a['max'])))
        else:
            for o in al[:a['max']]:
                print(_text(decisions.decision_text(o)))
                print('')
        return 0
    if a['fyi']:
        util.emit(decisions.fyi_list(al) if al else None)
        return 0
    if a['json']:
        if not (a['id'] or a['pending'] or a['run'] or a['item'] or a['task']) and len(al) > LIST_MAX:   # all of them was 1.9 MB on stdout
            f = osp.join(paths.kit_path('cache', create=True), 'decisions-all.json')
            jsonio.write_atomic(f, jsonio.dumps(al))
            print(f"{len(al)} decision(s), {len([o for o in al if o.get('status') == 'pending'])} pending -> {f} (kitbag.py shape {f}; narrow: -Run / -Task / -Item / -Id / -Pending)")
            return 0
        print(jsonio.dumps(al))
        return 0
    if not a['id']:   # an answered row keeps only the picked option, the rest stay in decide show (a 33-row run list was 4.7k tokens, usage 12-22)
        pick = lambda o: [c for c in o.get('options') or [] if isinstance(c, dict) and str(c.get('key') or '').upper() == str(o.get('answer') or '').strip().rstrip('.)').upper()]
        al = [o if o.get('status') == 'pending' else dict(o, options=pick(o), recommend='') for o in al]
    labels = lambda o: [c for c in o.get('options') or [] if isinstance(c, dict)]   # v1 string options stay: order() matches them to -Recommend
    cut_ids = [o.get('id') for o in al if not a['id'] and (any(len(str(o.get(k) or '')) > ROW_MAX for k in ('question', 'answer', 'rationale'))
                                                           or sum(len(str(c.get('label') or '')) for c in labels(o)) > ROW_MAX)]
    if cut_ids:
        clip = lambda s, n=ROW_MAX: re.sub(r'\s+', ' ', str(s or ''))[:n - 1].rstrip() + '…' if len(str(s or '')) > n else s
        al = [dict(o, **{k: clip(o.get(k)) for k in ('question', 'answer', 'rationale')},
                   options=[dict(c, label=clip(c.get('label'), 80)) if isinstance(c, dict) else c for c in o.get('options') or []]) if o.get('id') in cut_ids else o for o in al]
    util.emit(decisions.decision_list(al, 'log'))   # formats/decision-list.json; none: 'no decisions'
    if cut_ids:
        print(f'{len(cut_ids)} row(s) cut at {ROW_MAX} chars (…): decide show <id> prints one whole')
    if older:
        print(f'+{older} older answered decision(s): decide list -Run / -Task / -Item <x>, -Id <id>, or -Json (all, to a file)')
    return 0


# ---- answer: a person's (or a fixer's) answer; a scope pick records the scope word; a held MR's hand fix as a ready Agent call
def _hand_fix(o, said, ans):
    """buildy's `Still blocking after` ask answered hold: the Agent call that fixes its MRs by hand, '' for any other (two held MRs waited hours, 2026-12-25)."""
    if not re.match(r'Still blocking after\b', str(o.get('ask') or '')) or not re.match(r'(?i)\W*(?:B\s*[:.)]\s*)?hold\b', said):
        return ''
    from bossy.lib import crash_gate, orphans
    run, area = str(o.get('run') or ''), str(o.get('agent') or '')
    if why := crash_gate.ask_first(area, run):
        return f'HELD: {why}'
    recs = [r for r in util.read_json_files(paths.kit_path('launches')) if isinstance(r.get('args'), dict) and r['args'].get('run') == run]
    brief = str(max(recs, key=lambda r: str(r.get('at') or ''))['args'].get('brief') or '') if recs else ''
    read = f'`python -X utf8 {paths.KITLIB}/bossy/bossy.py decide show {o["id"]}`, the review text on the MRs' + (f', and area {area} of {brief} with its contracts' if brief else '')
    return 'HELD: start this now, unless the answer names who fixes it\n' + orphans.format_agent('devy', f'Fix {area} MRs by hand', '\n'.join((
        f'You are devy-{area}-hand (register with that id). Finish the held MRs of area {area} (run {run}): {o.get("item")}. Decision {o["id"]}: hold, fix it by hand.',
        f'Read first: {read}.', f'Open: {o["ask"]}', f'The reviewer: {said}', f'The answer, it wins: {ans}',
        'Work on the existing branches (crafty.py wt lease). A failing test first, the smallest fix, the related tests, push, one fresh review (revy), CI green, '
        'merge into the target through the kit (devtools.py merge); no deploy.')))


def _end_copies(d, o):
    """A new answer or a withdraw: the scope record its earlier yes was copied into ends with it (kit review 2026-12-30: a file stayed allowed for 30 days after his No)."""
    linked = o.pop('scopeId', None)
    for r in decisions.records(d):
        if r.get('parentId') == o['id'] and _is_copy(r) and r.get('status') == 'answered':
            r.update(status='withdrawn', withdrawnAt=paths.kit_stamp(), withdrawnBy='decide', withdrawnWhy=f"{o['id']} was answered again or taken back", statusBefore='answered', recordedBy=decisions.caller())
            _save(d, r)
            print(f"SCOPE WORD {r['id']} ended with {o['id']}: decide check no longer counts it")
    return linked


def _is_copy(r):
    """A scope record decide answer made from a plain yes to another question (an ask has a parentId too, but no files of its own answer)."""
    return r.get('gate') == 'scope' and r.get('parentId') and 'files' in r and r.get('agent') == 'coordinator'


def _answer(d, a, crew):
    i = a['id']
    o = _get(d, i)
    if not o:
        print(f'no decision {i}')
        return 1
    ans, by = a['answer'], a['by']
    if o.get('units'):
        print(f"REFUSED decide answer: {i} is the crash ask; bossy.py start -Ask {i} -Pick all | none | <numbers> records the answer and starts what he picked")
        return 1
    if not ans:
        print('usage: decide answer -Id <id> -Answer "<words>" [-Supersedes <ids>] [-Link <plan url>] [-NoPublish]')
        return 2
    if o.get('usedAt') and o.get('status') == 'answered':   # the used mark would stay: the new word would not count
        print(f"REFUSED decide answer: {i} was already used by {o.get('usedBy')} at {o.get('usedAt')}; a new word is its own record: "
              f"bossy.py decide record -Gate {o.get('gate') or '<gate>'} -Item {o.get('item') or '<item>'} -Question '<asked>' -Source chat|askuser -Answer '<words>'")
        return 1
    if o.get('kind') == 'envfix' and not re.match(r'(?i)\s*(done|cannot)\b', ans):   # the run reads the first word: only done lets it go on
        print(f"REFUSED decide answer: {i} is an ENV-FIX; -By <fixer> -Answer 'done: <what>' or 'cannot: <why>'")
        return 1
    mine = re.search(crew, str(by or ''))   # given in a crew agent's name: never read as a person's word
    if o.get('kind') == 'envfix' and decisions.caller()['agent'] and not mine:
        print(f"REFUSED decide answer: {i} is an ENV-FIX: name who fixed it: -By <fixer> -Answer 'done: <what>'")
        return 1
    closing = mine and o.get('gate') == 'plan' and o.get('status') == 'pending' and ans.startswith('superseded')   # briefy's launch -Check closes its older plan ask
    if o.get('kind') != 'envfix' and not closing and (why := decisions.crew_why('decide answer')):
        print(why)
        return 1
    was = word_kind(o) if o.get('status') == 'answered' and o.get('gate') in WORD_GATES else ''
    _end_copies(d, o)
    o.update(status='answered', answer=ans, by=by, answeredAt=paths.kit_stamp(), recordedBy=decisions.caller())
    if a['source'] in ('askuser', 'chat') and a['agent'] in ('', 'coordinator'):
        o['source'] = a['source']
    elif o.get('source') in ('askuser', 'chat'):   # a new answer never inherits the last one's source
        del o['source']
    if a['rationale']:
        o['rationale'] = a['rationale']
    if a['sup_ids']:
        o['supersedes'] = a['sup_ids']
    if o.get('gate') == 'scope':   # owner 2026-12-26: its own record words only the files a plain yes was asked for ([]: none)
        named, asked = asked_files(o)
        o['files'] = sorted(asked) if plain_yes(ans, o.get('options')) and names(named, [o.get('item'), o.get('task'), *(o.get('mrs') or [])]) else []
    _save(d, o)
    rn = a['rationale']
    _note(o.get('contracts'), f"DECISION {i} ANSWERED by {by}: {ans}{f' (Rationale: {rn})' if rn else ''}")
    print(f"answered {i} ({o.get('agent') or ''}, item {o.get('item') or ''}): {ans}")
    _say_merges(o, was)
    if o.get('gate') in WORD_GATES and o.get('kind') != 'envfix' and word_kind(o) == 'unclear':
        print(f'CONFIRM {confirm_text(o)}')
    _wake_askers(o, f'{i}: {ans}')
    opts = o.get('options') or []
    labels = ' '.join(str(x.get('label') or '') for x in opts if isinstance(x, dict))
    is_scope = o.get('gate') == 'scope' or bool(re.search(r'\boutside\b[^.?]{0,60}\b(area|paths?|scope)\b|\bscope[- ]?(ok|word|record)\b', f"{o.get('question') or ''} {labels}", re.I))
    m = re.search(r'-Gate scope -Item\s+(\S+)', str(o.get('question') or ''), re.I)
    sc_item = m.group(1).rstrip('.,;)') if m else (str(o.get('item') or '') if is_scope else '')
    from bossy.lib import outcomes
    sc_br = list(outcomes.agent_branches(o.get('agent') or '', o.get('run') or '') or []) if (sc_item or is_scope) else []
    if not sc_item and sc_br:
        sc_item = sc_br[0]
    pick = next((x for x in opts if isinstance(x, dict) and re.match(rf"^\s*{re.escape(str(x.get('key') or ''))}(\s*[:.)(—-]|\s*$)", ans, re.I)), None)
    said = str(pick.get('label') or '') if pick else ans
    if call := _hand_fix(o, said, ans):
        print(call)
    from crafty.lib import task_items
    if sc_item and not re.search(crew, by):
        deny = r"(?i)\b(split|hold|revert|separate|no|not|don'?t|deny|reject|refuse|never|keep|drop|skip|remove|exclude|decline|undo|without|narrow)\b"
        named_in, files = asked_files(o)   # owner 2026-12-26: this route words exactly the files its question names, for the branch it names
        files = files if names(named_in, [sc_item, o.get('task'), *(o.get('mrs') or [])]) else set()
        want = item_keys([sc_item, o.get('task'), *(o.get('mrs') or [])])   # never the agent's other branches: they may name other tasks
        named = {x.lower() for x in re.findall(r'\b(?:dec(?:-[a-z0-9]+)+|d-\d{8,}-[\w-]+)\b', ans, re.I)} - {i.lower()}
        fresh = util.now().timestamp() - util.fparam('decide.scopeWordHours') * 3600   # the -MaxHours of every scope check (wt.py, devtools.py)
        # a named id links even when the quoted label says "No merge." (dec-still-14); an unnamed old word only on a non-deny pick
        had = next((r for r in reversed(decisions.records(d)) if r.get('gate') == 'scope' and r.get('status') == 'answered' and not re.search(crew, str(r.get('by') or ''))
                    and (util.parse_at(r.get('answeredAt')) or util.now()).timestamp() >= fresh
                    and ('files' not in r or (files and files <= set(r['files']))) and not _negative(r)
                    and (str(r.get('id') or '').lower() in named or (not re.search(deny, said) and want & _rec_keys(r)))), None)
        if had and not re.search(deny, ans):   # the owner's scope word already exists on its task, branch or MR (dec-still-14: a quoted "No merge." in the label refused it)
            o['scopeId'] = had['id']
            _save(d, o)
            print(f"SCOPE WORD {had['id']} (scope {had.get('item')}) already covers {sc_item}: pass it to the agent (wt commit -ScopeOk {had['id']})")
        elif files and plain_yes(ans, opts):
            now = paths.kit_stamp()
            sc = {'id': task_items.new_name('dec', f'scope {sc_item}', d, cap=16), 'kind': 'decision', 'run': o.get('run'), 'agent': 'coordinator',
                  'item': sc_item, 'gate': 'scope', 'question': o.get('question'), 'options': [], 'blocking': False, 'status': 'answered', 'at': now,
                  'task': str(o.get('task') or ''), 'mrs': list(o.get('mrs') or []), 'branches': sc_br, 'answer': ans, 'by': by, 'source': 'chat',
                  'answeredAt': now, 'supersedes': [], 'parentId': i, 'files': sorted(files), 'recordedBy': decisions.caller()}
            _save(d, sc)
            o['scopeId'] = sc['id']
            _save(d, o)
            _note(o.get('contracts'), f"DECISION {i} SCOPE WORD {sc['id']} ({sc_item})")
            print(f"SCOPE RECORDED {sc['id']} (scope {sc_item}, from {i}): pass it to the agent (wt commit -ScopeOk {sc['id']})")
        else:
            print(f'scope ask {i}: no scope word: only a plain yes to exactly "{scope_form(sc_item, ["<full path>", ".."])}" gives one (else decide record -Gate scope -Item {sc_item} when the owner allows it)')
    if o.get('item') == 'standing-rules' and not re.search(crew, by):
        util.emit(outcomes.set_standing_rule_answer(i, ans, by))   # approved: in force
    if o.get('kind') != 'envfix':
        _pub(str(o.get('task') or ''), False, a['no_publish'], a['link'])   # a known task only
    return 0


def _say_merges(o, was=''):
    if o.get('kind') != 'envfix':
        from crafty.lib import process_gates
        for x in process_gates.end_merges(o, was):
            print(f'MERGE {x}')


# ---- wait: the record's folder changes (an answer is a write there) up to -MaxMinutes; -Id a,b,c: back at the first answer, a line per id
def _wait(d, a):
    from _kit.os_ import wait_change

    import time
    ids = a.get('ids') or {a['id']: a['id']}   # {the id as asked (printed): the record's}
    file = lambda i: osp.join(d, f'{ids[i]}.json')

    def look(i):   # ('gone' | 'unreadable' | 'answered' | 'withdrawn', record), None: open
        x = _get(d, ids[i])   # read at the write's moment: a file mid-replace reads as None, gone only when it is not there
        if not x:   # unreadable over 5 s: corrupt, not mid-replace
            try:
                return ('unreadable', x) if time.time() - osp.getmtime(file(i)) > 5 else None
            except OSError:
                return ('gone', x)
        return (x['status'], x) if x.get('status') in ('answered', 'withdrawn') else None

    def done():   # one answer or withdrawn question, or none left to wait for
        got = {i: look(i) for i in ids}
        return got if all(got.values()) or any(g and g[0] in ('answered', 'withdrawn') for g in got.values()) else None
    got = wait_change(done, [d], a['max_minutes'] * 60, 3) or {i: look(i) for i in ids}
    for i, g in got.items():
        if g and g[0] == 'withdrawn':
            print(f"WITHDRAWN {i} by {g[1].get('withdrawnBy') or '?'}: {g[1].get('withdrawnWhy') or 'no reason given'}. No answer comes: stop waiting for it; still needed: decide ask anew")
            continue
        if not g or g[0] != 'answered':
            print(f"PENDING {i} (no answer within {a['max_minutes']:g} min; wait again)" if not g else f'no decision {i}' + (f': {file(i)} does not parse' if g[0] == 'unreadable' else ''))
            continue
        rn, sid = g[1].get('rationale'), g[1].get('scopeId')
        print(f"ANSWERED {i}: {g[1].get('answer')}{f' [Rationale: {rn}]' if rn else ''}{f' [scope word: wt commit -ScopeOk {sid}]' if sid else ''}")
    return 0 if any(g and g[0] == 'answered' for g in got.values()) else 1


# ---- record: the coordinator records a person's word (gate, item, verbatim answer, source)
def _rule_fill(a):
    """-Rule <id>: an approved local-waiver standing rule (outcomes.local_waiver_rules) is the word of a proof gate (never scope, merge, deploy or data): fills the args; '' or the refusal."""
    rid, g = a['rule'], a['gate'] or 'proof'
    from bossy.lib import outcomes
    me = outcomes.person_id()
    r = next((x for x in outcomes.read_standing_rules() if x.get('id') == rid and outcomes.rule_in_force(x) and (not x.get('person') or str(x['person']) == me)), None)
    q = a['question'] or f'Waive the local test proof of this area (standing rule {rid})?'
    if not r or g != 'proof' or not a['item'] or rid not in outcomes.local_waiver_rules() or outcomes.rule_sensitive(g, q):
        return (f'REFUSED decide record: -Rule {rid} needs -Item, gate proof, an approved rule of yours (decide rules) that steps.dev.localWaiverRule names '
                '(unset: an auto rule that waives the local proof), and a question with no deploy / prod / data / customer word')
    a.update(gate=g, question=q, answer=str(r.get('text') or r.get('answer') or r.get('question')), source='rule', by=f'standing rule {rid}')
    return ''


NEG_RX = r"(?i)^\W*(no|nope|nah|stop|hold|held|cancel(l?ed)?|abort(ed)?|not (now|today|yet)|withdrawn?)\b"   # not "don't ...": standing-rule waivers start so


WAIVE_NO = r"(?i)^\W*(n(?!\w)|(wait|later|never|(i'?d )?rather not|(do not|d[o]?n['’]?t) waive)\b)"   # a waiver not given; "don't test it" gives it
WORD_GATES = ('deploy', 'merge', 'premerge', 'rollback')   # an answer that is no clear yes is asked once more
SCOPE_NO = r"(?i)^\W*(no(?!\s*(problem|objection|split(?!\s+(it|them|out|into|this(?!\s+time))\b)))\b|nope\b|nah\b|don['’]?t\b|do not\b|never\b|can(not|\s+not|['’]?t)\b|disallow|reject|refuse|den(y|ied)\b|revert|not (now|yet|allowed|approved|those|these|that)\b)"   # a hold / stop pick is a choice (dec-website-part-2)


def word_kind(rec):
    """A WORD_GATES record's answer: yes | no | noAll | wait | unclear (deploy_word_kind); a standing rule's text is judged by the rule check."""
    from bossy.lib import deploy_supervise
    if rec.get('source') == 'rule' and rec.get('gate') != 'deploy':
        return 'yes'
    return deploy_supervise.deploy_word_kind(deploy_supervise.rec_answer(rec), str(rec.get('question') or ''), rec['gate'], str(rec.get('item') or ''))


def confirm_text(rec):
    """What to do with an unclear answer: one confirmation; it is stored neither as a go nor as a no."""
    from bossy.lib.deploy_supervise import option_item
    g, item, ans = rec.get('gate'), rec.get('item'), str(rec.get('answer'))[:60].replace('"', "'")
    do, ask = _ask_form(g, item, option_item)
    listed = ask.startswith('Deploy')   # a -List word takes no -Question: the kit words it
    return (f"{rec.get('id')} answered \"{ans}\" for {item}: no plain yes, so no go yet. Ask the person ONCE a yes / no question that names it all (\"{ask}\", with its MRs when the answer limits them), "
            f"quoting it in \"..\"; their plain yes ('yes, {do}' always counts): decide record -Gate {g} -Item {item} " + ('' if listed else '-Question "<that question>" ')
            + f"-Source askuser|chat -Answer yes{' -List <id of the deploy list shown before the yes>' if listed else ' [-Mrs <only the MRs that may go>]'}; their no: the same with it")


def _negative(rec):
    """'' for a go or an unclear answer; else the kind of a no: a WORD_GATES answer by word_kind (no, noAll, wait), another yes / no gate by NEG_RX."""
    from bossy.lib import deploy_supervise
    ans, q = deploy_supervise.rec_answer(rec), str(rec.get('question') or '')
    if rec.get('gate') in WORD_GATES:
        k = word_kind(rec)
        return k if k in ('no', 'noAll', 'wait') else ''
    go_gates = ('close', 'secret', 'data', 'scope')   # yes / no gates; a plan / proof 'no, X' is a choice
    rx = SCOPE_NO if rec.get('gate') == 'scope' else NEG_RX
    return 'no' if rec.get('gate') in go_gates and rec.get('source') != 'rule' and re.match(rx, deploy_supervise.answer_text(ans)) and not deploy_supervise.proceed_word(ans, q) else ''


def full_suite_word(did):
    """rule-full-near: did names a person's yes to a full suite (decide record -Gate other -Item full-suite) in the last 12 h (tidy-24: an owner-approved run was refused); read from the main clone (a kit worktree has its own runtime)."""
    o = _get(paths.kit_path('decisions', kit=paths.main_clone()), did) if re.fullmatch(r'[\w.-]+', str(did or '')) else None
    at = util.parse_at((o or {}).get('answeredAt'))
    age = util.now().timestamp() - at.timestamp() if at else -1
    return bool(o and o.get('item') == 'full-suite' and o.get('gate') == 'other' and o.get('status') == 'answered' and o.get('source') != 'rule'
                and not re.search(_crew_rx(), str(o.get('by') or '')) and run_yes(o) and 0 <= age < 12 * 3600 and not decisions.no_word(o, paths.main_clone()))


def _withdraw(d, a, crew):
    """decide withdraw -Id <id> [-By <person>] [-Rationale <why>]: status withdrawn (logged); check never counts it again."""
    if not a['id']:
        print('usage: decide withdraw -Id <id> [-By <person>] [-Rationale <why>]')
        return 2
    if re.search(crew, str(a['by'] or '')) or (a['agent'] and a['agent'] != 'coordinator'):   # a take-back is a person's word too
        print(f"REFUSED decide withdraw: a withdraw is a person's word ({a['by']}); the coordinator runs it without -Agent, -By names the person")
        return 1
    f = osp.join(d, f"{a['id']}.json")
    was = jsonio.read_json(f) or {}
    own = was.get('status') == 'pending' and was.get('askedBy') in (None, decisions.caller())   # its own open question: it may take that back (none: asked before 2026-12-30)
    if not own and (why := decisions.crew_why('decide withdraw')):
        print(why)
        return 1
    if not isinstance(jsonio.read_json(f), dict):   # aged out, or torn
        aged = [r for r in log.read_log(['decisions-log'], log.ALL) if r.get('event') == 'answered' and r.get('id') == a['id']]
        if not aged:
            print(f"decide withdraw: no decision {a['id']}")
            return 1
        jsonio.write_state(f, {**{k: v for k, v in aged[-1].items() if k not in ('event', 'stream')}, 'status': 'answered'}, 2)   # its file aged out, its no still holds (deploy_no): written back to be withdrawn
    with locks.locked(f):
        o = jsonio.read_for_write(f)
        was = o.get('status')
        o.pop('scopeId', None)
        o.update(status='withdrawn', withdrawnAt=paths.kit_stamp(), withdrawnBy=a['by'], withdrawnWhy=a['rationale'], statusBefore=was, recordedBy=decisions.caller())
        jsonio.write_state(f, o, 2)
    log.write_log('decisions-log', 'withdrawn', {'id': a['id'], 'gate': o.get('gate'), 'item': o.get('item'), 'by': a['by'], 'was': was, 'answeredAt': o.get('answeredAt'), 'recordedBy': o['recordedBy']})
    print(f"WITHDRAWN {a['id']} ({o.get('gate')} {o.get('item')}), was {was}: decide check no longer counts it")
    if was == 'answered':
        _end_copies(d, o)
        _say_merges(o)
    elif was == 'pending' and not decisions.caller()['agent']:   # its asker may be waiting; who takes back its own question knows
        _wake_askers(o, f"{a['id']}: withdrawn{f' ({why})' if (why := a['rationale']) else ''}")
    return 0


def _nospec(d, a):
    """decide nospec -Id <id> -Rationale <why>: the answer changes no spec rule (the spec gate stops asking for its change line)."""
    f = osp.join(d, f"{a['id']}.json")
    if not (a['id'] and a['rationale']) or not osp.isfile(f):
        print('usage: decide nospec -Id <decision id> -Rationale <why the spec stays as it is>')
        return 2
    with locks.locked(f):
        o = jsonio.read_for_write(f)
        o['noSpecChange'] = a['rationale']
        jsonio.write_state(f, o, 2)
    log.write_log('decisions-log', 'nospec', {'id': a['id'], 'why': a['rationale']})
    print(f"NOSPEC {a['id']}: no spec change ({a['rationale']})")
    return 0


def _deploy_item(item):
    """A deploy word names its target(s): a repo name or a target's stem (svc for svc-staging) is refused with the
    targets it could mean, production marked (its own named word); an env outside repos[].deploys (an env-option change) passes."""
    from bossy.lib import deploys
    ts = deploys.deploy_targets()
    names = [t.lower() for t, _, _ in ts]
    want = [x.strip() for x in str(item).split(',') if x.strip()]
    near = [(t, p) for x in want if x.lower() not in names for t, r, p in ts if r.lower() == x.lower() or t.lower().startswith(x.lower() + '-')]
    if not near:
        return ''
    say = ', '.join(f"{t}{' (production: its own named word)' if p else ''}" for t, p in dict.fromkeys(near))
    return (f"REFUSED decide record: -Item {item} is no deploy target, it could mean {say}. Record the word per target the person named "
            f"(-Item {near[0][0]}); a word for staging never counts for production. Deploy targets: {', '.join(dict.fromkeys(t for t, _, _ in ts))}")


def _to_list(a):
    """-List: the yes to a list of commits the person was shown (deploy list): the kit words the question, the answer is a plain yes; '' or the refusal."""
    x = jsonio.read_json(osp.join(paths.kit_path('deploys'), f"{a['list']}.json")) if re.fullmatch(r'list-[0-9a-f]+', a['list']) else None
    if a['gate'] != 'deploy' or not isinstance(x, dict) or x.get('env') != a['item']:
        return f"REFUSED decide record: -List {a['list']} is no list shown for a deploy of {a['item']} (bossy.py deploy list -Env {a['item']})"
    if a['question'] or a['mrs'] or a['commit'] or not re.fullmatch(r'\W*(?:(?:yes|yep|ok|okay|sure|go|ahead|please|approved?|deploy|ship|it|all|everything)\b\W*)+', a['answer'].lower()):
        return 'REFUSED decide record: a yes to a list is a plain yes to all of it, no -Question, -Mrs or -Commit; else show a list of only what may go (deploy list -Commit, deploy pick)'
    a.update(question=f"Deploy {a['item']} now?", list=x)
    return ''


def _say_stops(o):
    """After a deploy yes is recorded: each later step that would still refuse it, said now and not one refusal at a time (one yes needed four records, 2026-12-31)."""
    from bossy.lib import deploys
    from bossy.lib.deploy_supervise import auto_covers, option_item
    from crafty.lib import process_gates
    if option_item(o.get('item')):
        return
    envs = list(dict.fromkeys(t for t, _, _ in deploys.deploy_targets() for x in process_gates.rec_list(o)['list'] if process_gates.deploy_covers(x, t)))
    left = process_gates.deploy_left_out(o['id'], envs)
    if left:
        print(f"STOPS LATER: {len(left)} MR(s) stay left out of {', '.join(envs)}: " + ', '.join(f"{x} ({r.get('id')})" for r, x in left[:5]) + (' ..' if len(left) > 5 else ''))
    ask = [e for e in envs if left or not auto_covers(o, e)]
    if not o.get('list') and (ask or not envs) and (left or word_kind(o) == 'yes'):
        print('STOPS LATER: deploy merge, tag and run refuse this yes, it was given to no list. Now: ' + '; '.join(f'bossy.py deploy list -Env {e}' for e in ask or ['<env>'])
              + ", show it; their plain yes to it: decide record -Gate deploy -Item <env> -Source askuser|chat -Answer yes -List <id>. That one record covers every MR on the list")


def _record(d, a, crew):
    if not a['item'] and a['task'] and a['gate'] != 'deploy':   # -Item takes a task id: -Task alone names it, -Rule too; a deploy word names its target (faults 2026-12-18)
        a['item'] = a['task']
    if why := _rule_fill(a) if a['rule'] else decisions.crew_why('decide record') or (_to_list(a) if a['list'] else ''):   # -Rule: the owner's standing answer, any agent's to use
        print(why)
        return 1
    g, item, q, ans, src, by = a['gate'], a['item'], a['question'], a['answer'], a['source'], a['by']
    if not (g in GATES and item and q and ans and src):
        bad = [f'-Gate {g or "(none)"} (one of {"|".join(GATES)})'] if g not in GATES else []
        bad += [f for f, v in (('-Item', item), ('-Question', q), ('-Answer', ans), ('-Source', src)) if not v]
        print(f"usage: decide record -Gate {'|'.join(GATES)} -Item <env|task|MR> -Question <q> -Answer <pick, verbatim> -Source askuser|chat [-By <person>] [-Mrs | -Commit | -List <the deploy list shown before the yes; no -Question>] [-Task <id>] [-Supersedes <ids>] [-NoPublish]")
        print(f"decide record: missing or wrong: {', '.join(bad)}")   # after usage: the fault class keys on ^usage: (faults 2026-12-14: -Gate test, no -Question)
        return 2
    if src == 'coordinator':   # the coordinator's own choice: logged as its own, never a person's word (decide check: "no person")
        if (a['agent'] and a['agent'] != 'coordinator') or g not in ('other', 'plan') or a['sup_ids']:
            print("REFUSED decide record: -Source coordinator is for the coordinator only, gate other or plan, never -Supersedes: the other gates need a person's word")
            return 1
        by = a['by'] = 'coordinator'
    elif re.search(crew, by) or (a['agent'] and a['agent'] != 'coordinator'):
        print(f'REFUSED decide record: -By names the person who gave the word, never an agent or the coordinator ({by}); omit -By (default owner) or name the person; the coordinator runs it without -Agent')
        return 1
    if g == 'deploy' and (why := _deploy_item(item)):
        print(why)
        return 1
    neg = _negative({'gate': g, 'answer': ans, 'question': q})
    if g == 'deploy' and neg and re.search(r'(?i)\bwithdr|\bdec-[\w-]+\d|\b(take|takes|took) back\b|\brevok', ans):
        print(f'REFUSED decide record: "{ans}" takes back an earlier word; decide withdraw -Id <that id> (logged; check stops counting it). A no is never recorded as a word')
        return 1
    rx = util.task_tag_rx()
    task = util.norm_task(a['task']) if a['task'] else (util.norm_task(item) if rx and re.search(rx, item) else '')
    now = paths.kit_stamp()
    from crafty.lib import task_items
    o = {'id': task_items.new_name('dec', q, d, cap=16), 'kind': 'decision', 'run': a['run'], 'agent': 'coordinator', 'item': item, 'gate': g,
         'question': q, 'options': [], 'blocking': False, 'contracts': a['contracts'], 'status': 'answered', 'at': now, 'task': task,
         'mrs': [util.mr_ref(m) for m in config.split_list(a['mrs'])], 'answer': ans, 'by': by, 'source': src, 'answeredAt': now,
         'supersedes': a['sup_ids'], 'commit': a['commit'], 'recordedBy': decisions.caller(), **({'list': a['list']} if a['list'] else {})}
    _save(d, o)
    if task:
        _track_decision(task, o['id'])
    _note(a['contracts'], f"DECISION {o['id']} RECORDED ({g} {item}) by {by} via {src}: {ans}")
    print(f'RECORDED {o["id"]} ({g} {item}): "{ans}" by {by} via {src} at {now}. Pass the id to the agent (decide check -Id)')
    _say_merges(o)
    if neg:
        from bossy.lib import deploys
        from crafty.lib import process_gates
        lost = g == 'deploy' and '!' not in item and not [t for t, _, _ in deploys.deploy_targets() for x in config.split_list([item]) if process_gates.deploy_covers(x, t)]
        print(f'HOLD {o["id"]}: answer {neg}: decide check counts it as no word and it outranks older words for {item}'
              + (f'; WATCH {item} names no deploy target, repo or group: it holds nothing else, record it per target' if lost else ''))
    elif g in WORD_GATES and word_kind(o) == 'unclear':
        print(f'CONFIRM {confirm_text(o)}')
    else:
        print(f"CHECKED AS: decide check -Id {o['id']} -Gate {g} -Item {item}{CONSUMERS.get(g, '')}")
    if g == 'deploy' and not neg:
        _say_stops(o)
    _pub(task, bool(a['task']), a['no_publish'], a['link'])
    return 0


def _rule_id_word(d, a):
    """-Id <standing rule id> (no decision file; tidy-23: rule-local-env refused by precheck PROOF, finish, buildy): a local-waiver rule
    is a proof word for -Item: reuse its record for the item, else record it (decide record -Rule) -> (decision id, ''); else ('', why)."""
    rid, items, gates = a['id'], config.split_list([a['item']]), config.split_list([a['gate']])
    from bossy.lib import outcomes
    if osp.isfile(osp.join(d, f'{rid}.json')) or not any(r.get('id') == rid for r in outcomes.read_standing_rules()):
        return '', ''
    if 'proof' not in gates or not items or rid not in outcomes.local_waiver_rules():
        return '', (f'standing rule {rid} is a word only for gate proof with -Item, and only an approved local-waiver rule '
                    f'(steps.dev.localWaiverRule; unset: {",".join(outcomes.local_waiver_rules()) or "none"})')
    by = f'standing rule {rid}'
    since = util.now().timestamp() - a['max_hours'] * 3600
    old = [o for o in reversed(decisions.records(d)) if o.get('status') == 'answered' and o.get('by') == by and o.get('gate') == 'proof' and util.has(o.get('item'), items)
           and (at := util.parse_at(o.get('answeredAt'))) and at.timestamp() >= since]
    if old:
        return old[0]['id'], ''
    import contextlib, io
    sub = {**a, 'rule': rid, 'gate': 'proof', 'item': items[0], 'question': '', 'agent': '', 'no_publish': True, 'mrs': [], 'commit': '', 'task': ''}
    with contextlib.redirect_stdout(io.StringIO()) as out:   # check prints one WORD / NO-WORD line: callers read the first
        rc = _record(d, sub, _crew_rx())
    m = re.match(r'RECORDED (\S+)', out.getvalue())
    return (m[1], '') if rc == 0 and m else ('', f'standing rule {rid} not recorded: {out.getvalue().strip()[:160]}')


# ---- check: a person's word for a gate (-Id, or -Gate + -Item / -Mrs); -Use spends it once
def _later_scope_no(answered, word, files, tasks):
    """The newer no to a scope question on the word's item (its task, branch or MR) about these files, or None."""
    from crafty.lib import process_gates
    want, keys = {f.replace('\\', '/') for f in files or word.get('files') or []}, item_keys(_rec_keys(word), tasks)
    for r in answered:
        asked = asked_files(r)[1]
        if r is not word and (r.get('gate') == 'scope' or asked and str(r.get('gate') or '') in SCOPE_ASK_GATES) and process_gates._at(r) > process_gates._at(word) and _negative({**r, 'gate': 'scope'}) \
                and keys & _rec_keys(r) and (not asked or not want or asked & want):
            return r
    return None


def _check_each(d, a, crew):
    """A scope check of several files that no single word covers: every file by its own word (each asked alone gives one yes a file). The WORD lines, '' when a file has none."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        good = all(_check(d, {**a, 'files': f}, crew) == 0 for f in config.split_list([a['files']]))
    return ''.join(dict.fromkeys(out.getvalue().splitlines(True))) if good else ''


def _check(d, a, crew):
    if a['id'] and (got := _rule_id_word(d, a)) != ('', ''):
        if not got[0]:
            print(f"NO-WORD id {a['id']}: {got[1]}")
            return 1
        a = {**a, 'id': got[0]}
    if a['id'] and [g.lower() for g in config.split_list([a['gate']])] == ['scope'] and ((src := _get(d, a['id'])) or {}).get('scopeId') and src.get('gate') != 'scope':
        a = {**a, 'id': src['scopeId']}   # an owner's answer under another gate (dec-today-2): the scope record its decide answer linked is the word
    i, mrs_in, commit, agent = a['id'], a['mrs'], a['commit'], a['agent']
    if not (i or (a['gate'] and (a['item'] or mrs_in))):
        print('usage: decide check (-Id <id> [-Item <env|task|mr>,..] [-Gate <g>,..] | -Gate <gate> (-Item <env|task> | -Mrs <refs>)) [-Commit] [-MaxHours 12] [-Use -Agent <id>] [-Branch <b> -Files <outside files>: an owner question-box yes naming them is a scope word]   (with -Id a non-gate -Gate such as ask is ignored)')
        return 2
    want_mrs = [util.mr_ref(m) for m in config.split_list(mrs_in)]
    items, gates = config.split_list([a['item']]), [g.lower() for g in config.split_list([a['gate']])]
    want_tasks = [t for t in (util.norm_task(x) for x in items) if t]
    item_refs = [util.mr_ref(x) for x in items if re.search(r'!\d+$', x)]
    from bossy.lib import outcomes
    imap = list(outcomes.item_task_map() or []) if items else []   # a run item <-> its task: one answer counts for both
    since = util.now().timestamp() - a['max_hours'] * 3600
    why = []
    low = lambda v: v.lower() if isinstance(v, str) else v
    by_run, mine = {}, {}   # run -> its items; the same, only those naming an asked item
    for e in imap:
        by_run.setdefault(low(e.get('run')), []).append(e)
        if util.has(e.get('agent'), items) or any(util.has(x, items) for x in (e.get('items') or [])):
            mine.setdefault(low(e.get('run')), []).append(e)
    of_run = lambda m, run: m.get(low(run), []) + (m.get('*', []) if low(run) != '*' else [])
    bad = []
    recs = decisions.records(d, bad)
    answered = [o for o in reversed(recs) if o.get('status') == 'answered' and o.get('kind') != 'envfix']
    from crafty.lib import process_gates
    if set(WORD_GATES + ('scope',)) & set(gates):   # by answer time: a use rewrites an older yes's file; a later scope No beats an older yes
        answered.sort(key=lambda o: clock.parse(o.get('answeredAt'), naive=True) or datetime.datetime.max, reverse=True)
    rec_list = process_gates.rec_list
    kit_ask = len([g for g in gates if g in GATES])   # the split list, never the raw -Gate string ('deploy,')
    alias = {}   # scope: a word on the item's task id, branch or MR counts for all three (dec-still-14, dec-guest-prices)

    tracked = functools.cache(lambda: jsonio.read_tracking()['tasks'])

    def same_item(rec):
        if 'want' not in alias:
            alias['want'] = item_keys(items + want_mrs, tracked())
        return bool(alias['want'] & _rec_keys(rec))

    files = config.split_list([a.get('files')]) if a.get('files') else []

    word = askuser_word(answered, a.get('branch'), files) if gates == ['scope'] else None

    def ok(rec):
        if word is not None and rec is word:
            return not i or str(rec.get('id') or '').lower() == i.lower()
        rl = rec_list(rec) or {}
        rec_refs = list(rl.get('refs') or [])
        list_ok = len([x for x in items if util.has(x, rl.get('list') or [])]) + len([x for x in item_refs if util.has(x, rec_refs)]) > 0
        rec_tasks = [t for e in of_run(by_run, rec.get('run')) if ((e.get('agent') and str(e['agent']).lower() == str(rec.get('agent') or '').lower())
                                                                          or util.has(rec.get('item'), e.get('items') or [])) for t in (e.get('tasks') or [])]
        their = [t for e in of_run(mine, rec.get('run')) for t in (e.get('tasks') or [])]
        rt, ri = str(rec.get('task') or ''), str(rec.get('item') or '')
        if rec.get('gate') == 'proof':   # a waiver on a run (its name or its launch task) covers that run's tasks (dec-website-12)
            rec_tasks += [t for e in imap if e.get('run') != '*' and ((ri and util.has(e.get('run'), [ri])) or (rt and util.has(e.get('task'), [rt])))
                          for t in (e.get('tasks') or []) + (e.get('areaTasks') or [])]
        item_ok = (not items or util.has(rec.get('item'), items) or list_ok or (rt and util.has(rt, want_tasks)) or any(util.has(t, want_tasks) for t in rec_tasks)
                   or (rt and util.has(rt, their)) or any(x and util.has(x, items) for x in list(rec.get('mrs') or []) + list(rec.get('branches') or []))
                   or (rec.get('gate') == 'scope' and any(any(len(s) >= 6 and util.has(s, re.split(r'[/_.-]', x)) for s in (rt, ri)) for x in items)))
        rm = list(rec.get('mrs') or [])
        mr_ok = not want_mrs or not [m for m in want_mrs if not util.has(m, rm + rec_refs)] or (rec.get('gate') == 'deploy' and not rm and ri and util.has(ri, items))
        if i:
            gate_ok = str(rec.get('id') or '').lower() == i.lower() and bool(rec.get('gate') or a['item'] or want_mrs or ((ri or rt) and not kit_ask)) and \
                (util.has(rec.get('gate'), gates) if len(gates) > 1 else (not rec.get('gate') or not kit_ask or str(rec.get('gate')).lower() == gates[0].lower()))
        else:
            gate_ok = util.has(rec.get('gate'), gates) or (not rec.get('gate') and [g.lower() for g in gates] == ['proof'] and rec.get('source') == 'rule'
                                                          and str(rec.get('by') or '').removeprefix('standing rule ') in waivers)   # dec-local-env-57 without -Id
        if gate_ok and rec.get('gate') == 'scope' and not (item_ok and mr_ok) and (items or want_mrs):
            item_ok = mr_ok = same_item(rec)
        return gate_ok and item_ok and mr_ok

    waivers = outcomes.local_waiver_rules() if [g.lower() for g in gates] == ['proof'] else []   # only a proof check reads the rules
    tgs = config.setting('deploy.triggers', None) if not i and 'deploy' in gates else None
    rps = list(dict.fromkeys(str(m).split('!')[0].split('/')[-1] for m in want_mrs))

    def auto(k):   # deploy.triggers {<env | repo>: auto}; a repo: every target it deploys to; production only under its own key (deploy_supervise.auto_word)
        from bossy.lib import deploy_supervise
        tg = [dp.get('target') for r in config.repos() if r.get('name') == k
              for dp in (r.get('deploys') or []) if isinstance(dp, dict) and dp.get('target')]
        return all(deploy_supervise.auto_word(t) for t in tg) if tg else deploy_supervise.auto_word(k)
    all_auto = isinstance(tgs, dict) and bool(tgs) and bool(items or rps) and not [k for k in items + rps if not auto(k)]
    held = confirmed = False
    ask_gate = 'deploy' if 'deploy' in gates else next((g for g in gates if g in ('merge', 'premerge', 'close', 'rollback', 'secret', 'data', 'scope')), None)
    for dd, stored in [(r if r.get('gate') or not ask_gate else {**r, 'gate': ask_gate}, r) for r in answered if ok(r)]:   # an ask stored with no gate, named by -Id: read as the gate asked for
        judged = dd.get('gate') in WORD_GATES and not [g for g in gates if g in GATES and g not in WORD_GATES]   # -Gate merge,scope,other,proof asks for a waiver, not for a merge
        if neg := _negative(dd if judged or dd.get('gate') not in ('merge', 'premerge', 'rollback') else {**dd, 'gate': 'close'}):   # a waiver may start "don't test": NEG_RX only; a no / hold / wait is never a go (2026-12-08: "no stop (owner withdrew ...)" printed WORD)
            if dd.get('gate') == 'scope' and files and asked_files(dd)[1] and not asked_files(dd)[1] & {f.replace('\\', '/') for f in files}:
                continue   # a No about other files
            why.append(f"{dd['id']} answered {neg} (\"{str(dd.get('answer'))[:60]}\"): a hold, never a word; it outranks older words and deploy.triggers auto")
            held = True
            break
        if rid := _rule_ended(dd):
            why.append(f"{dd['id']}: the owner took back standing rule {rid}: no word; ask him (decide ask)")
            continue
        if _is_copy(dd) and (up := _get(d, dd['parentId'])) and not (up.get('status') == 'answered' and plain_yes(up.get('answer'), up.get('options'))):
            why.append(f"{dd['id']} copied the yes to {dd['parentId']}, which is {up.get('status')} \"{str(up.get('answer') or '')[:60]}\" now: no word")
            continue
        if dd.get('gate') == 'scope' and (no := _later_scope_no(answered, dd, files, tracked())):   # without -Id too: a no to a question asked under another gate is not among the answers read
            why.append(process_gates._no_text(no, 'no'))
            continue
        if 'files' in dd and (not dd['files'] or any(f.replace('\\', '/') not in dd['files'] for f in files)):
            why.append(f"{dd['id']} is a word for {', '.join(dd['files']) or 'no file (no plain yes to the one question form)'} only")
            continue
        at = util.parse_at(dd.get('answeredAt'))
        if not judged and dd.get('gate') in ('merge', 'premerge'):
            keys = item_keys(items + want_mrs or [dd.get('item')], tracked())
            hold = next((o for o in answered if o.get('gate') in ('merge', 'premerge') and process_gates._at(o) >= process_gates._at(dd) and keys & _rec_keys(o)
                         and (_negative({**o, 'gate': 'close'}) or re.match(WAIVE_NO, str(o.get('answer') or '')))), None)
            if hold:
                why.append(process_gates._no_text(hold, 'no'))
                held = True
                break
        no = '' if not judged else process_gates.merge_no(recs, bad, dd, items + want_mrs) if 'merge' in dd['gate'] else \
            process_gates.deploy_no(recs, bad, items or rec_list(dd)['list'] + rps, clock.parse(dd.get('answeredAt'), naive=True), dd['gate'])
        if judged and not no and not re.search(crew, str(dd.get('by') or '')):   # newest first: a yes seen before an unclear answer confirmed it
            kd = word_kind(dd)
            if kd == 'unclear' and confirmed:
                why.append(f"{dd['id']} is no word of its own: a newer yes confirmed it")
                continue
            confirmed = confirmed or kd == 'yes'
            no = confirm_text(dd) if process_gates._open_unclear(dd, kd) else ''
        if no:
            why.append(f"{dd['id']}: {no}")   # with -Id too: a newer no, or a no on the repo, beats it
            held = True
            break
        # a rule's word: a proof record (the -Gate list is "any of"), or a scope record asked with proof / scope gates only
        ask_waiver = not dd.get('gate') and [g.lower() for g in gates] == ['proof'] and str(dd.get('by') or '').removeprefix('standing rule ') in waivers   # dec-local-env-57: a local-waiver rule's plain ask answer
        rule_word = dd.get('source') == 'rule' and gates and (dd.get('gate') == 'proof' or ask_waiver or (dd.get('gate') == 'scope' and not [g for g in gates if g not in ('proof', 'scope')])) and \
            not outcomes.rule_sensitive(str(dd.get('gate') or ''), f"{dd.get('question') or ''} {dd.get('ask') or ''}")
        if dd.get('source') == 'rule' and not rule_word:   # name the gate: a rule's word counts only as a proof / scope word
            g_rec = dd.get('gate') or 'ask'
            mixed = g_rec in ('proof', 'scope') and (not gates or (g_rec == 'scope' and [g for g in gates if g not in ('proof', 'scope')]))
            why.append(f"{dd['id']} is a standing-rule answer under gate {g_rec}, not a person's word: " + (
                f"check it with -Gate {g_rec} only (checked: {','.join(gates) or 'none'})" if mixed
                else "its question is deploy / data / prod / customer-visible: a person answers it" if g_rec in ('proof', 'scope')
                else f"a rule counts only for gate proof or scope (checked: {','.join(gates) or 'none'}; ask again with -Gate proof)"))
            continue
        if re.search(crew, str(dd.get('by') or '')):
            why.append(f"{dd['id']} answered by {dd.get('by')}, no person")
            continue
        wb = process_gates.word_block(dd, want_mrs + (item_refs if judged and 'merge' in dd['gate'] else []), commit, since, agent, items, a['repo'])
        if wb:
            why += [wb] if isinstance(wb, str) else list(wb)
            continue
        pn = process_gates.deploy_word_pin(dd) if all_auto and not want_mrs else {}
        if pn.get('pinned') and not pn.get('not'):   # dec-deploy-20 (!721) shadowed auto for !724; an exclusion ("not !X") stays the owner's limit
            why.append(f"{dd['id']} is pinned and no -Mrs shows it covers the batch: deploy.triggers auto covers it")
            continue
        if not at or at.timestamp() < since:
            why.append(f"{dd['id']} older than {a['max_hours']} h")
            continue
        if decisions.unlogged(stored):
            if _negative({**dd, 'answer': decisions.logged_answer(stored)}):   # the log says No: as a No, older words do not count
                why.append(f"{dd['id']}: the decisions log holds a No, its file was changed by hand: no word")
                held = True
                break
            why.append(f"{dd['id']}: its file does not match the decisions log, so no decide verb wrote this answer: the main session records the person's word again")
            continue
        if a['use']:   # under the record's lock: two agents never both use one word
            df, used_by = osp.join(d, f"{dd['id']}.json"), agent or 'unknown'
            with locks.locked(df):
                cur = jsonio.read_for_write(df)
                won = cur if cur.get('usedAt') else None
                if not won:
                    cur.update(usedAt=paths.kit_stamp(), usedBy=used_by, usedFor=items)   # usedFor: the deploy session's envs
                    jsonio.write_state(df, cur, 2)
            if won and process_gates.word_block({**won, 'gate': dd.get('gate')}, [], '', since, agent, items, a['repo']):
                why.append(f"{dd['id']} already used by {won.get('usedBy')} at {won.get('usedAt')} (a deploy word serves one deploy of its env: until deploy record, a rollback or 12 h)")
                continue
            if not won:
                log.write_log('decisions-log', 'used', {'id': dd['id'], 'gate': dd.get('gate'), 'usedBy': used_by})   # reuse: no new use
        mr_s = (' ' + ','.join(dd.get('mrs'))) if dd.get('mrs') else ''
        pin = '' if dd.get('gate') == 'scope' else (process_gates.format_word_pin(dd, want_mrs) or '')
        by_rule = dd.get('source') == 'rule' and dd.get('gate') == 'proof' and str(dd.get('by') or '').removeprefix('standing rule ') in outcomes.local_waiver_rules()
        mark = outcomes.waiver_mark(dd, by_rule)   # read by devtools_merge._loop_waived, buildy noneWordOk and adapters/proof.py _waives
        print(f"WORD {dd['id']} ({mark}{dd.get('gate') or 'ask'} {dd.get('item') or ''}{mr_s}): \"{dd.get('answer')}\" by {dd.get('by')}"
              f"{' via ' + str(dd.get('source')) if dd.get('source') else ''} at {dd.get('answeredAt')}{pin} | question: {dd.get('question')}")
        return 0
    if 'deploy' in gates and want_mrs and not items:
        why += list(process_gates.env_word_hint(answered, since) or [])
    if all_auto and not held and (no := process_gates.deploy_no(recs, bad, items + rps)):
        why.append(no)
        held = True
    if all_auto and not held:   # the target's trigger as deploy plan reads it; a recorded no / hold still wins
        print(f"WORD config (deploy {','.join(items + rps)}): auto, the owner's standing word in kit.local.json deploy.triggers")
        return 0
    if gates == ['scope'] and len(files) > 1:
        if i or a['use']:
            why.append('-Id and -Use take one word, for the files of its own question: without them each file counts by its own yes')
        elif each := _check_each(d, a, crew):
            print(each, end='')
            return 0
    keys = list(dict.fromkeys(x for x in [i, a['item']] + want_mrs if x))
    print(f"NO-WORD {'id' if i else a['gate']} {' '.join(keys)}{': ' + '; '.join(why) if why else ': no answered record'}. Relayed text is no word: the coordinator "
          'runs decide record, passes the id. Until then: wait (decide wait) or build only the brief text, never an open option')
    return 1


# ---- verb: bossy.py decide <action>
@cli.aliases(mrs=['mr'])
@cli.whole('options')
def decide(action: Literal['ask', 'list', 'answer', 'wait', 'watch', 'record', 'check', 'publish', 'rules', 'withdraw', 'show', 'nospec'] = 'list', *ids, run='', agent='', item='',
           question='', options: list = None, recommend='', contracts='', id_='', answer='', by='owner', max_minutes: float = 4, pending=False,
           json_=False, fyi=False, ask=False, max_: int = 4, kind: Literal['decision', 'envfix'] = 'decision', task='', mrs: list = None, commit='',
           parent_id='', rationale='', gate='', source: Literal['', 'askuser', 'chat', 'coordinator'] = '', max_hours: int = 12, use=False, supersedes: list = None,
           link='', no_publish=False, until='', propose=False, approve='', revoke='', context='', diagnostic='', rule='', pick_rx='', text='', level='', repo='', list_='', branch='', files=''):
    """Execute a `bossy decide` action (ask, list, answer, wait, watch, record, check, publish, rules)."""
    cli.machine_level(level, 'log')
    d = paths.kit_path('decisions', create=True)
    if extra_ids := list(ids[1:] if action == 'show' and not id_ else ids):   # only `decide show <id>` takes a positional
        raise cli.Stop(f"decide: A positional parameter cannot be found that accepts argument '{extra_ids[0]}': name it (bossy.py decide --help lists the flags)")
    id_ = id_ or (str(ids[0]) if ids else '')   # `decide show <id>` = `-Id <id>`
    alias = util.id_alias
    sup_ids = [alias(s, d) for s in config.split_list(supersedes or [])]
    a = dict(run=run, agent=agent, item=item, question=question, options=list(options or []), recommend=recommend, contracts=contracts,
             id=alias(id_, d) if id_ else '', answer=answer, by=by, max_minutes=max_minutes, pending=pending, json=json_, fyi=fyi, ask=ask, max=max_,
             kind=kind, task=task, mrs=list(mrs or []), commit=commit, parent_id=parent_id, rationale=rationale, gate=gate, source=source,
             max_hours=max_hours, use=use, sup_ids=sup_ids, link=link, no_publish=no_publish, context=context, diagnostic=diagnostic, rule=rule, repo=repo, list=list_, branch=branch, files=files)
    crew = _crew_rx()   # a gate word is a person's: an agent or the coordinator as -By is none
    if action == 'ask':
        return _ask(d, a)
    if action in ('list', 'show'):   # show: 33 agent calls were refused (tidy-19)
        return _list(d, a)
    if action == 'answer':
        return _answer(d, a, crew)
    from bossy.lib import outcomes
    if action == 'rules':
        rc = outcomes.standing_rules(propose=propose, approve=approve, revoke=revoke, by=by, json_=json_, rule=rule, pick=pick_rx, text=text, until=until)
        if isinstance(rc, int):   # it printed its lines and returned the exit code
            return rc
        util.emit(rc)
        return 0
    if action == 'publish':
        pt = util.norm_task(task)
        if not pt:
            print('usage: decide publish -Task <id> [-Link <plan / brief url>]   (the Decisions checklist of the task, items updated in place)')
            return 2
        pr = outcomes.publish_decisions(pt, link)
        util.emit(pr)
        return 1 if re.match(r'^(SKIP|NONE) ', _text(pr)) else 0
    if action == 'wait':
        return _wait(d, {**a, 'ids': {i: alias(i, d) for i in config.split_list([id_])}})
    from crafty.lib import process_gates
    if action == 'watch':
        new = process_gates.watch_decisions(d, max_minutes)
        util.emit(new)
        return 0 if new else 1   # 1: no new ask before the time ran out
    if action == 'record':
        return _record(d, a, crew)
    if action == 'withdraw':
        return _withdraw(d, a, crew)
    if action == 'nospec':
        return _nospec(d, a)
    return _check(d, a, crew)
