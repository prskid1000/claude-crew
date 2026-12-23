"""deploy_supervise: the deploy part of the supervise sweep and the deploy words (lib/deploy_supervise.py).
supervise_flags_deploys (hooks.py): a done task live on a test env -> inTest (due tasks by name; LIVE NOT IN TEST ACT); the plan cached (DEPLOY ASK / GO / RETRY, held / waiting lines).
Deploy words: auto_word, proceed_word, deploy_word_kind, deploy_condition (decide, deploy run and deploy merge read them; deploys.py re-exports these names).
Usage: import from a lib module (no CLI). Exit codes: none (library).

Sections: L16-616 supervise"""
import datetime, json, re, subprocess
import os.path as osp

from _kit import clock, config, host, jsonio, log, paths, proc, tracker
from _kit.config import uniq as _uniq
from bossy.lib import util
from bossy.lib.deploys import _c, _ls, _mem, _nt, _repo_of, canon_mr, qa_run_start


# ---- supervise: inTest moves, the cached plan, deploy words
def auto_word(t):
    """True when deploy.triggers gives <t> the standing auto word: a test target by its resolved trigger, a production one only under its own
    exact key (a group or repo key never covers production: a person's word)."""
    tgs = config.setting('deploy.triggers', None)
    own = isinstance(tgs, dict) and str(tgs.get(t) or '').lower() == 'auto'
    return config.deploy_trigger(t) == 'auto' and (own or not _nt(t))


def auto_due(plan_, at, prev=None):
    """[{target, mrs, branch, since, how}] of READY plan targets with the auto word, never one only a person deploys (2026-12-10: merged work sat undeployed for hours, nothing
    spawned opsy); since: the oldest merge, else the previous plan's since, else <at>."""
    old = {x.get('target'): x.get('since') for x in _ls((prev or {}).get('autoDue')) if isinstance(x, dict)}
    out = []
    for p in [p for p in plan_ if p.get('status') == 'READY' and p.get('target') and _ls(p.get('mrs')) and auto_word(p['target'])]:
        t, rn = p['target'], {_repo_of(b.get('mr')) for b in _ls(p.get('mrs')) if b.get('mr')}
        br = _uniq([(_ls(d.get('from')) or [r.get('target') or ''])[0] for r in config.repos() if r.get('name') in rn for d in _ls(r.get('deploys'))
                    if isinstance(d, dict) and d.get('target') == t])
        ms = sorted((util.parse_at(b.get('mergedAt')).timestamp(), str(b['mergedAt'])) for b in _ls(p.get('mrs')) if util.parse_at(b.get('mergedAt')))
        from pokey.lib import deployed   # the row's own deploy verb: a merge-deployed row has no deploy run (12-11 signal)
        from bossy.lib.deploy_schedule import manual_why
        rows = [(r, d) for r in config.repos() if r.get('name') in rn for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target') == t]
        if rows and all(manual_why(d) for _, d in rows):
            continue   # only a person deploys it (deploy schedule's same test): opsy has nothing to run (12-11: deploy run refused, the flag stayed)
        how = _uniq([deployed.run_deploy_kind(d, 'plan', {'repo': r, 'env': t}) or '' for r, d in rows])
        out.append({'target': t, 'mrs': len(_ls(p.get('riding'))) or len(_ls(p.get('mrs'))), 'branch': ', '.join(b for b in br if b) or 'its source branch',
                    'since': ms[0][1] if ms else old.get(t) or at, 'how': '; '.join(h for h in how if h)})
    return out


def answer_text(answer):
    """The answer without its quote, option key ('B: ', '2) ') or a leading please: 'B: Not today' and 'please hold' read as the no they are."""
    a = re.sub(r"(?i)^[\s\"'‘“*-]*owner(?:\s+(?:said|says|chat|via|askuser\w*|in|at|ist|utc|\d[\w:.~-]*))*\s*:\s+", '', str(answer or ''))   # 'owner 2026-11-20: hold' is the hold
    return re.sub(r"(?i)^[\s\"'‘“*-]*(?:(?:option\s+)?\(?[a-z0-9][.:)]+\s*(?=[\s\"'‘“*-]*\w))?[\s\"'‘“*-]*(?:(?:please|pls|sorry)\b[\s,]*(?=\w))?", '', a).strip()


def rec_answer(rec):
    """A record's answer; a bare option key ('B', '(b)') = that option's label."""
    from _kit import decisions
    a = str(rec.get('answer') or '')
    key = re.sub(r'(?i)^option\s+|[\s,]*(please|pls|thanks|thank you)$', '', a.strip(' .:)(!')).lower()
    return next((str(c.get('label') or a) for c in decisions.order(rec) if isinstance(c, dict) and key and str(c.get('key') or '').lower() == key), a)


def proceed_word(answer, question=''):
    """True for a 'no ...' that means go: no problem / worries / issue / objection, don't wait; a bare 'no need' / 'no wait' only when
    the question asks to wait or hold (dec-staging-wait); a negation after the phrase keeps it a no."""
    a = answer_text(answer)
    m = re.match(r"(?i)^\W*(?:no (?:problems?|worries|issues?|objections?)\b|(?:no need to|do not|d[o]?n['’]?t) (?:wait|hold (?:it|back|off))\b|(no need|no wait)\b(?!\s+(?:to|for)\b))", a)
    if not m or (m.group(1) and not re.search(r'(?i)\b(wait|hold)\b', str(question or ''))):
        return False
    return not re.search(r"(?i)\b(but|except|however|hold|held|keep|until|tomorrow|later|not|do not|d[o]?n['’]?t|never|stop|leave|cancel)\b", a[m.end():])


# the only answers that are a go: each word is on these lists, one of them a GO word (the coordinator, 2026-12-23: deny patterns missed a new wording in each of three reviews)
GO = r'yes+|yep|yeah|yup|y|sure|ok|okay|go|proceed|approved?|confirm(?:ed)?|lgtm'
GO_VERBS = {'deploy': 'deploy|deployment|ship|include|cherrypick', 'merge': 'merge', 'premerge': 'merge', 'rollback': 'rollback|revert'}
FILLER = 'it|this|them|now|please|pls|thanks|thank|you|both|all|everything|full|the|a|and|to|on|of|do|ahead|just|only|also|let|mrs?|recommended'
REF = rf'https?://\S+?/{host.MR_SEG_RX}/\d+|[\w./-]*!\d+'   # the refs deploy_word_pin reads: one it misses is a go with no pin
SHA = r'(?:pinned\s+(?:at|to)|pin|commit|sha|head)\s+(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b'


CHANGE = r'Change (?P<kv>[\w./:-]+=[^\r\n<>]*?) on (?P<env>\S+) now\?'   # the kit's question for one env option


def change_word(rec):
    """KEY=value when the record asks for one env option on one env, else ''; its yes is never a deploy's, not even where the env is a deploy target."""
    m = re.fullmatch(CHANGE, str(rec.get('question') or '').strip()) if (rec.get('gate') or 'deploy') == 'deploy' else None
    return m['kv'] if m else ''


def option_item(item):
    """True for an item (less its 'deploy-' prefix, as rec_list) that is no deploy target, repo, MR or group: a word for an env option change (decide check before it, deploy record after it)."""
    from crafty.lib import process_gates
    tgs = [d.get('target') for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target')]
    rl = process_gates.rec_list({'gate': 'deploy', 'item': item}, True)
    return bool(rl['list']) and not rl['refs'] and not [x for x in rl['list'] if '!' in x or config.repo_row(x) or [t for t in tgs if process_gates.deploy_covers(x, t)]]


def _own_names(its):
    """The name words of the one item (several items: a name picks one; a task or branch 'fix-stop-x': its words are no names)."""
    same = {'prod': 'production', 'stage': 'staging', 'stg': 'staging'}
    known = {t for r in config.repos() for n in (r.get('name'), *_ls(r.get('aliases')), *(d.get('target') for d in r.get('deploys') or [] if isinstance(d, dict))) for t in re.findall(r'[a-z0-9]+', str(n or '').lower())}
    return {t for x in re.findall(r'[a-z0-9]+', its[0].lower()) if x in known for t in (x, same.get(x, x), *(k for k, v in same.items() if v == x))} if len(its) == 1 else set()


def two_mrs(raw):
    """True when two of these MR refs share repo!n but are not one MR: another group or host (a/web!7, b/web!7); a ref that gives neither fits any."""
    from crafty.lib import process_gates
    seen = {}
    for x in raw:
        path = re.sub(rf'(?i)^https?://|/_git(?=/)|/{host.MR_SEG_RX}/\d+.*$|!\d+$', '', str(x).strip()).lower()
        seen.setdefault(process_gates.pin_ref(x), []).append('/' + path)
    return any(not a.endswith(b) and not b.endswith(a) for ps in seen.values() for a in ps for b in ps)


def word_names(rec):
    """([deploy targets its item covers], [MR refs of its item and -Mrs]), sorted; None when one of its names is neither, or two MRs would read as one (a/web!7, b/web!7)."""
    from crafty.lib import process_gates
    rl, mrs = process_gates.rec_list(rec, True), [x for x in _ls(rec.get('mrs')) if x]
    refs = {process_gates.pin_ref(x) for x in [*rl['refs'], *mrs]}
    rest = [x for x in rl['list'] if process_gates.pin_ref(x) not in refs]
    if [x for x in refs if not re.fullmatch(r'[\w.-]+!\d+', x)] or [l for l in (rl['refs'], [process_gates.pin_ref(x) for x in mrs]) if len(set(l)) < len(l)] \
            or two_mrs([*(x for x in rl['list'] if process_gates.pin_ref(x) in refs), *mrs]):
        return None
    tgs = _uniq([str(d['target']) for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict) and d.get('target')])
    hits = [[t for t in tgs if process_gates.deploy_covers(x, t)] for x in rest]
    return (sorted({t for h in hits for t in h}), sorted(refs, key=lambda x: (x.split('!')[0], int(x.split('!')[1])))) if all(hits) else None


def fixed_question(rec):
    """The one question the kit writes for a word-gate record (its gate, item, MRs, commit), '' when the record does not name what would go out: a target,
    MRs or version missing, a name that is none. Its bare yes covers what it names, so nothing is ever read out of a hand-worded question."""
    g, v, (to, refs) = rec.get('gate') or 'deploy', str(rec.get('commit') or ''), word_names(rec) or ([], [])
    if v and not re.fullmatch(r'(?=\S*\d)[\w.+-]+', v):
        return ''
    to, mrs, at = ', '.join(to), ', '.join(refs), f' at {v}' if v else ''
    if g in ('merge', 'premerge'):
        return f'Merge {mrs}{at} now?' if mrs and not to else ''
    if g == 'rollback':
        return f'Roll back {to} to {v} now?' if to and v and not mrs else ''
    return f"Deploy {to}{at} now{f': {mrs}' if mrs else ''}?" if to else ''


def asked_fixed(rec):
    """True when a bare yes to this record is a go: its whole question is the kit's own (fixed_question; an env option: 'Change <KEY=value> on <env> now?'), its options only Yes / No."""
    from _kit import decisions
    q, item = str(rec.get('question') or '').strip(), str(rec.get('item') or '')
    if [c for c in decisions.order(rec) if c.get('label') not in ('Yes', 'No') or c.get('description')]:
        return False
    if change_word(rec) or (rec.get('gate') or 'deploy') == 'deploy' and option_item(item):
        return bool(change_word(rec)) and re.fullmatch(CHANGE, q)['env'] == item and not rec.get('mrs') and not rec.get('commit') and ',' not in item and \
            (option_item(item) or item in [d.get('target') for r in config.repos() for d in _ls(r.get('deploys')) if isinstance(d, dict)])
    return bool(q) and q == fixed_question(rec)


def bare_go(rec):
    """True for a plain yes to a deploy question that leaves nothing out, whatever else keeps it from being a go (a time, an unknown wording): once used, it took no MR out (deploy_left_out)."""
    q = str(rec.get('question') or '')
    return bool(is_go(rec_answer(rec), 'deploy', str(rec.get('item') or '')) and re.match(
        r"(?i)\W*(?:(?:is it )?(?:ok(?:ay)?|ready|fine) to |(?:can|may|shall|should) (?:i|we) )?(?:full |(?:cherry[ -]pick|merge) and )?(?:(?<=full )deploy of|(?:re-?)?deploy(?:ing)?|(?:re-?)?releas(?:e|ing)|ship(?:ping)?|roll(?:ing)? ?out|go live)\b", q)
        and not re.search(r"(?i)\b(no|not|never|don['’]?t|hold\w*|held|skip\w*|without|exclud\w*|except|but|leav\w*|keep\w*|drop\w*|minus|instead|apart from|other than)\b", q))


def is_go(answer, gate='deploy', item=''):
    """True only when the allow-list covers the whole answer, less the MR refs and the commit (they pin it, deploy_word_pin) and the name of its one item;
    a word that is not on it (no, but, except, another target, a typo) or a question mark: never a go."""
    a = re.sub(r'\(owner(?:\s+(?:said|says|chat|via|askuser\w*|in|at|ist|utc|\d[\w:.~-]*))*\)\W*$', '', answer_text(answer).lower())   # its source at the end: 'yes (owner chat 2026-12-22)'
    if re.search(r'\b(no|not|except|without)!\d', a):   # 'yes, not!5': no repo of that name
        return False
    named, a = re.search(REF, a), re.sub(rf'(?i){REF}|{SHA}', ' ', a)
    for rx, to in ((r'\broll(?:ing)?(?: (?:it|this|them))?[ -]?back\b', 'rollback'), (r'\bcherry[ -]pick\b', 'cherrypick'), (r'\bdo it\b', 'yes'), (r'\bas is\b', ' ')):
        a = re.sub(rx, to, a)
    if not named and re.search(r'cherrypick|\bmrs?\b', a) and re.search(r'\b(only|just)\b', a):   # 'yes, only cherry-pick', 'yes, just the MR': which one, and is it a deploy?
        return False
    its = [x for x in str(item or '').lower().split(',') if x.strip()]
    if len(its) == 1 and re.search(r'\w[-/_]\w', its[0]):
        a = re.sub(rf'(?<![\w/-]){re.escape(its[0].strip())}(?![\w/-])', ' ', a)
    mine = _own_names(its)
    left = [w for w in re.split(r"[\s,.;:!&+()\"'‘’“”*_–—-]+", a) if w and w not in mine and not (len(w) > 4 and [t for t in mine if t.startswith(w)])]   # 'orders' for ordersapi
    verb = GO_VERBS[gate]
    return all(re.fullmatch(f"{GO}|{verb}|{FILLER}{'|merge' if gate == 'deploy' and re.search(r'\b(deploy|deployment|ship)\b', a) else ''}", w) for w in left) and any(re.fullmatch(f'{GO}|{verb}', w) for w in left)


def deploy_word_kind(rec):
    """Classify a word-gate record's answer (deploy, merge, premerge, rollback) -> yes (is_go, to the kit's own question or with the gate's verb) | wait | no | noAll (a clear refusal) | unclear (all else: asked once more, never a go)."""
    answer, gate = rec_answer(rec), rec.get('gate') or 'deploy'
    a, verb = answer_text(answer), gate if gate in ('deploy', 'rollback') else 'merge'
    aw = config.setting('deploy.answerWords', None) if gate == 'deploy' else None
    own = False
    for k in ('noAll', 'no', 'wait', 'yes'):
        rx = '|'.join(re.escape(str(x)) for x in _ls(_mem(aw, k)))
        if rx and re.match(f'(?i)^({rx})' + (r'\W*$' if k == 'yes' else r'(?=\W|$)'), a):
            if k != 'yes':
                return k
            own = True
    if own or is_go(answer, gate, str(rec.get('item') or '')):
        from crafty.lib import process_gates
        its = [*process_gates.rec_list(rec, True)['refs'], *_ls(rec.get('mrs'))]
        if not its and (gate == 'rollback' or change_word(rec)) and re.search(REF, answer_text(answer)):   # 'yes, only svc!5' to a rollback or an env option
            return 'unclear'
        if its and [x for x in re.findall(REF, answer_text(answer)) if not process_gates.deploy_pin_covers({'mrs': its}, x) and not (x[0] == '!' and [y for y in its if str(y).endswith(x)])] and not re.search(r'(?i)\b(include|also|plus|add)\b', a):
            return 'unclear'   # 'yes, svc!9' to a question about svc!5: a slip, or another MR
        return 'yes' if asked_fixed(rec) or re.search(rf"(?i)\b({GO_VERBS[gate]}|roll(ing)? ?(it |this |them )?back|cherry[ -]pick)\b", a) else 'unclear'
    if proceed_word(a, rec.get('question')):   # 'no problem, go': no refusal, but no plain yes
        return 'unclear'
    if re.match(r'(?i)^(wait|later|retry|not yet)\b', a) or (not re.match(r'(?i)^(no|nope|nah)\b', a) and re.search(r'(?i)\b(tomorrow|tonight|later today)\b', a.split('(')[0])):
        return 'wait'
    others = r'(?! (all )?(the )?(others?|rest)\b)'
    no = re.match(r"(?i)^(no|nope|nah|d[o]?n['’]?t|do not|never|skip|hold|held|not|stop|cancel(l?ed)?|abort(ed)?|withdr[ae]wn?|revoked?)\b", a) or \
        re.search(rf"(?i)\b(keep|keeps|stays?|remains?|leave)\b{others}[^.;]*\b(held|on hold)\b|\b(no|never|d[o]?n['’]?t|do not)\s+{verb}|\b(hold|held)\b{others}\s+(all|every|any)\b", a)
    if no:
        return 'noAll' if re.search(r"(?i)\b(all|any|every|never|until)\b|\b(keep|keeps|stays?|remains?|leave)\b[^.;]*\bheld\b", a) else 'no'
    if re.match(r"(?i)^(n(?!\w)|(pause|postpone|delay|freeze(?! is over)|on hold|put (it |this )?on hold|absolutely not|(i'?d )?rather not|let['’]?s (not(?! wait)|wait|hold)|let us (not(?! wait)|wait|hold))\b)", a) or \
            re.match(rf"(?i)^({GO}|{verb})\b[\s,.:;-]*((but|it|do it|please|just|actually|sorry)[\s,]+)*(hold(?!-)|pause|wait|later|no(?=\W*$|[,.;!])|not (now|today|yet))\b{others}(?!\s+\S*!\d)", a):   # 'yes but not today', 'ok, no'
        return 'wait'
    return 'unclear'


def deploy_run_records():
    """List non-args launch records matching deploy tracking with their run names."""
    out = []
    for r in util.read_json_files(paths.kit_path('launches')):
        if osp.basename(str(r.get('_file'))).startswith('args-'):
            continue
        rn = r.get('run') or (r['args'].get('run') if isinstance(r.get('args'), dict) else None)
        if rn:
            r['run'] = str(rn)
            out.append(r)
    return out


def deploy_condition(answer):
    """Parse conditional deploy trigger clause ('until run <r> done' / 'until tasks <ids> merged' / 'until <phrase> is merged')."""
    a = str(answer or '')
    m = re.search(r'(?i)\buntil\s+run\s+(?P<r>[\w.-]+)\s+(is\s+)?(done|finished|ended|merged)\b', a)
    if m:
        return {'kind': 'run', 'id': m['r'], 'text': f"run {m['r']} done"}
    m = re.search(r'(?i)\buntil\s+tasks?\s+(?P<k>[\w-]+(\s*,\s*[\w-]+)*)\s+(is\s+|are\s+)?merged\b', a)
    if m:
        ks = config.split_list([m['k']])
        return {'kind': 'tasks', 'keys': ks, 'text': f"tasks {', '.join(ks)} merged"}
    m = re.search(r'(?i)\buntil\s+(all\s+of\s+)?(the\s+)?(?P<p>[\w .-]+?)\s+(is\s+|are\s+)?(merged|done|finished)\b', a)
    if not m:
        return None
    want = re.sub(r'[^A-Za-z0-9]', '', m['p']).lower()
    if not want:
        return None
    rn = _uniq([r['run'] for r in deploy_run_records() if re.sub(r'[^A-Za-z0-9]', '', r['run']).lower() == want])
    if len(rn) == 1:
        return {'kind': 'run', 'id': rn[0], 'text': f'run {rn[0]} done'}


def deploy_condition_met(cond):
    """Evaluate whether a parsed deploy wait condition is satisfied."""
    if cond['kind'] == 'run':
        newest = {}
        for r in [r for r in deploy_run_records() if r['run'] == cond['id']]:
            k = osp.basename(str(r.get('script')))
            if k not in newest or (util.parse_at(r.get('at')) or clock.MIN) >= (util.parse_at(newest[k].get('at')) or clock.MIN):
                newest[k] = r
        return bool(newest) and all(r.get('completed') for r in newest.values())
    tks = list(jsonio.read_tracking()['tasks'].values())
    for k in cond.get('keys') or []:
        tk = next((t for t in tks if t and (str(t.get('task')) == k or str(t.get('key')) == k)), None)
        if not (tk and (tk.get('allMergedAt') or tk.get('done'))):
            return False
    return True


def _sid(d):
    m = re.match(r'^(?:dec|envfix)-(.+)$', str(d.get('id') or ''))
    return m.group(1) if m else str(d.get('id') or '').split('-')[-1]


def deploy_holds(cache, cache_file='', now=None, fold=False):
    """Resolve active deploy hold states per environment -> env -> {target, state, sid, text, ...}."""
    now = now or util.now()
    hold = {}
    if not cache:
        return hold
    tgs = _uniq([str(x).split(':', 1)[0].strip() for x in _ls(cache.get('ask'))] + [re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(x)) for x in _ls(cache.get('ready'))])
    tgs = [t for t in tgs if t]
    if not tgs:
        return hold

    def at_of(d):
        return util.parse_at(d.get('answeredAt')) or now
    wd = util.fparam('deploy.wordsDays')
    words = {}
    dl = list(log.read_log(['decisions-log'], now - datetime.timedelta(days=wd)))   # a generator: two passes below
    gone = {d.get('id') for d in dl if d.get('event') == 'withdrawn'}   # decide withdraw: the word is no word any more
    rows = [{**d, 'answer': rec_answer(d)} for d in dl if d.get('event') == 'answered' and d.get('gate') == 'deploy' and d.get('kind') != 'envfix' and str(d.get('answer') or '').strip() and d.get('id') not in gone and not (change_word(d) and deploy_word_kind(d) == 'yes')]   # a no to one holds, as decide check says
    from bossy.lib.decide import confirm_ask
    from crafty.lib import process_gates
    for d in sorted(rows, key=at_of):
        its = config.split_list([str(d.get('item') or '')])
        wide = deploy_word_kind(d) != 'yes'   # a no on the repo or a group holds each target (deploy_no)
        for t in [t for t in tgs if t in its or (wide and any(process_gates.deploy_covers(x, t) for x in its))]:
            words.setdefault(t, []).append(d)
    cfg_hold = config.split_list(_ls(config.setting('deploy.hold', [])))

    def wait_of(t, d):
        ans, at = str(d.get('answer') or '').strip(), at_of(d)
        m = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', ans)
        if m:
            la = at.astimezone()
            rt = la.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
            retry = rt + datetime.timedelta(days=1) if rt <= la else rt
        else:
            retry = at + datetime.timedelta(minutes=util.fparam('deploy.waitRetryMinutes'))
        why = 'host busy' if re.search(r'(?i)\bbusy\b', f"{d.get('question')} {ans}") else f"wait ({d.get('by')})"
        return {'target': t, 'state': 'waiting' if now < retry else 'due', 'sid': _sid(d), 'why': why, 'retry': retry, 'text': f'{t} waiting: {why}, retry {util.hhmm(retry)} ({_sid(d)})'}
    dirty, used = False, None
    covers = None
    for t in tgs:
        if t in cfg_hold:
            hold[t] = {'target': t, 'state': 'held', 'sid': 'deploy.hold', 'new': [], 'text': f'{t} held by config: deploy.hold'}
            continue
        ws = words.get(t) or []
        if not ws:
            continue
        d = ws[-1]
        sid, kind = _sid(d), deploy_word_kind(d)
        cond = deploy_condition(d.get('answer')) if kind in ('wait', 'no', 'noAll') else None
        if cond:
            asked_id = str(_mem(cache.get('condAsked'), t) or '')
            met = deploy_condition_met(cond)
            st = 'until' if not met else 'asked' if asked_id == str(d.get('id')) else 'met'
            if st == 'met' and fold:
                cache.setdefault('condAsked', {})[t] = str(d.get('id'))
                dirty = True
            hold[t] = {'target': t, 'state': st, 'sid': sid, 'why': cond['text'], 'text': f"{t} condition met: {cond['text']} ({sid}), owner asked" if met else f"{t} held until {cond['text']} ({sid})"}
            continue
        if kind == 'wait':
            hold[t] = wait_of(t, d)
        elif kind in ('yes', 'unclear'):
            if used is None:
                used = process_gates.used_words(now - datetime.timedelta(days=wd))
            if str(d.get('id')) in used:
                ub = used[str(d.get('id'))]
                if ub and any(str(b.get('agent')) == ub and b.get('status') != 'left' for b in util.read_json_files(paths.kit_path('board'))):
                    hold[t] = {'target': t, 'state': 'held', 'sid': sid, 'new': [], 'text': f'{t} deploying: word {sid} used by {ub}'}
                elif auto_word(t) and (old := next((x for x in reversed(ws[:-1]) if deploy_word_kind(x) in ('no', 'noAll', 'wait')), None)):
                    hold[t] = {'target': t, 'state': 'held', 'sid': _sid(old), 'new': [], 'text': f'{t} held: the yes after {_sid(old)} is used; a new yes or decide withdraw'}
                continue
            if kind == 'unclear':   # decide check hands it back too
                hold[t] = {'target': t, 'state': 'unclear', 'sid': sid, 'item': d.get('item'), 'ask': confirm_ask({**d, 'item': t, 'mrs': [*_ls(d.get('mrs')), *process_gates.rec_list(d)['refs']]}), 'text': f"{t} waits for one confirmation: {sid} answered \"{str(d.get('answer'))[:60]}\""}
                continue
            w = [x for x in ws if deploy_word_kind(x) == 'wait' and (now - at_of(x)).total_seconds() / 3600 < util.fparam('deploy.waitWordHours')]
            pin = process_gates.deploy_word_pin(d) or {}
            covers = covers or process_gates.deploy_pin_covers
            mrs = _ls(_mem(cache.get('mrsOf'), t))
            cov = [m for m in mrs if covers(pin, str(m))]
            out_ = [m for m in mrs if str(m) not in cov]
            if pin.get('pinned') and mrs and not cov:
                continue
            hold[t] = wait_of(t, w[-1]) if w else {'target': t, 'state': 'go', 'sid': sid, 'by': d.get('by'), 'pin': pin, 'cov': cov, 'out': out_, 'text': f'{t} approved: {sid}'}
        elif kind in ('no', 'noAll'):
            by = d.get('by') or 'owner'
            if kind == 'noAll':
                hold[t] = {'target': t, 'state': 'held', 'sid': sid, 'new': [], 'text': f'{t} held by {by}: {sid}'}
                continue
            known = isinstance(cache.get('mrsOf'), dict) and t in cache['mrsOf']
            mrs = _ls(_mem(cache.get('mrsOf'), t))
            snap = _mem(cache.get('held'), t)
            mine = bool(snap) and str(snap.get('id')) == str(d.get('id'))
            cov = [canon_mr(str(m)) for m in _ls(d.get('mrs')) + (_ls(snap.get('mrs')) if mine else (mrs if not _ls(d.get('mrs')) else []))]
            new = [m for m in mrs if canon_mr(str(m)) not in cov]
            if known and ((not mine and not _ls(d.get('mrs'))) or (fold and new)):
                cache.setdefault('held', {})[t] = {'id': str(d.get('id')), 'mrs': _uniq(cov + [canon_mr(str(m)) for m in new])}
                dirty = True
            hold[t] = {'target': t, 'state': 'ask' if new else 'held', 'sid': sid, 'new': new, 'text': f'{t} held by {by}: {sid}'}
    if dirty and cache_file:
        jsonio.write_atomic(cache_file, json.dumps(cache, indent=2, ensure_ascii=False, default=str))
    return hold


_HEADS = {}


def deploy_heads(names):
    """Fetch deploy branch tip SHAs per repo via parallel `git ls-remote`, returning None if unreachable."""
    runs = {}
    for n in _uniq([n for n in names if n and n not in _HEADS]):
        _HEADS[n] = None
        rp = next((r for r in config.repos() if r.get('name') == n), {})
        bs = sorted(set(str(d.get('branch')) for d in _ls(rp.get('deploys')) if d.get('branch')))
        if bs and rp.get('checkout') and osp.exists(rp['checkout']):
            try:
                runs[n] = proc.spawn_hidden(['git', '-C', str(rp['checkout']), 'ls-remote', 'origin'] + [f'refs/heads/{b}' for b in bs], group=False,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace')
            except OSError:
                pass
    for n, p in runs.items():
        try:
            o, _ = p.communicate(timeout=20)   # param-ok: hang bound
        except subprocess.TimeoutExpired:
            proc.kill_tree(p.pid)
            continue
        if not p.returncode and o.strip():
            _HEADS[n] = ';'.join(sorted(l for l in o.splitlines() if l))
    return _HEADS


def deploy_rows_settled(rows):
    """Return True if all deploy rows for an MR are live, N/A, or absent from deploy branch."""
    return bool(rows) and not [r for r in rows if r.get('state') not in ('DEPLOYED', 'N/A') and not (r.get('state') == 'NOT-DEPLOYED' and re.match(r'^not on .* yet$', str(r.get('detail') or '')))]


def supervise_flags_deploys(auto_fix=False, sw=None):
    """Collect deploy-related supervise flags ({level, what, action}) and info lines."""
    now = util.now()
    within = sw.within if sw else (lambda n: True)
    bounded = sw.bounded if sw else (lambda skill, a: util.kit_cmd(skill, a).out.splitlines())
    stamp = lambda: paths.kit_stamp('stored', now)
    res, holds, qa_by_task = [], None, None

    def flag(level, what, action):
        res.append({'level': level, 'what': what, 'action': action})
    from crafty.lib import process_gates
    if auto_fix:
        for o in list(jsonio.read_tracking()['tasks'].values()):
            o = o or {}
            if not within('deploy checks'):
                break
            done_t = util.parse_at(o.get('doneAt'))
            if not o.get('done') or not done_t or (now - done_t).days > util.fparam('deploy.doneLookbackDays'):
                continue

            def after(r):
                if r == 'closed':
                    return True
                rs = qa_run_start(r)
                return rs is not None and rs >= done_t
            if any(after(str(x)) for x in _ls(o.get('qaCovered'))):
                continue
            lc = util.parse_at(o.get('liveCheckedAt'))
            if lc and (now - lc).total_seconds() / 60 < util.fparam('deploy.inTestSweepMinutes' if _ls(o.get('liveOn')) else 'deploy.inTestRetryMinutes'):   # live: the sweep's pace; pending: the retry's
                continue
            if qa_by_task is None:
                qa_by_task = {}
                for rf in process_gates.qa_run_files('run.json'):
                    rf = str(rf)
                    j = jsonio.read_json(rf) or {}
                    ids = [str(s.get('id')) for it in _ls(j.get('items')) if isinstance(it, dict) for s in _ls(it.get('subtasks')) if isinstance(s, dict)] + [str((j.get('tracker') or {}).get('parent') or '')]
                    for q in _uniq([x for x in ids if x and x != 'None']):
                        qa_by_task.setdefault(q, []).append(osp.basename(osp.dirname(rf)))
            covered = [x for x in qa_by_task.get(str(o.get('task')), []) if x and after(x)]
            if covered:
                jsonio.set_task_fields(o['task'], {'qaCovered': covered})
                continue
            rns = sorted(set(_c(str(m)).split('!', 1)[0] for m in _ls(o.get('mrs')) if m))
            hs = deploy_heads(rns)
            hk = f"{','.join(sorted(_ls(o.get('mrs'))))}|{'|'.join(f'{r}={hs[r]}' for r in rns)}" if rns and all(hs.get(r) for r in rns) else None
            if hk and o.get('liveSettled') and o.get('liveHeads') == hk:
                jsonio.set_task_fields(o['task'], {'liveCheckedAt': stamp()})
                continue
            raw = bounded('pokey', ['deployed', '-Mrs', ','.join(_ls(o.get('mrs'))), '-Json'])
            txt = '\n'.join(raw).strip()
            if not re.match(r'^[\[{]', txt):
                for w in [l for l in raw if l.startswith('WATCH ')]:
                    flag('WATCH', f"deployed check {o.get('task')}: {w[6:]}", 'Supervise checks it again next round.')
                continue
            try:
                rows = json.loads(txt)
            except ValueError:
                continue
            rows = rows if isinstance(rows, list) else [rows]
            lca = stamp()
            live = [t for t in _uniq([r.get('target') for r in rows if r.get('target')])
                    if not [r for r in rows if r.get('target') == t and r.get('state') not in ('DEPLOYED', 'N/A')]
                    and [r for r in rows if r.get('target') == t and r.get('state') == 'DEPLOYED'] and len(_ls(o.get('mrs'))) == len([r for r in rows if r.get('target') == t])]
            new = [t for t in live if t not in _ls(o.get('liveOn'))]
            fields = {'liveCheckedAt': lca, 'liveHeads': o.get('livePending'), 'liveSettled': bool(o.get('livePending') and deploy_rows_settled(rows)), 'livePending': hk}
            if new:
                fields['liveOn'] = _uniq(_ls(o.get('liveOn')) + new)
            jsonio.set_task_fields(o['task'], fields)
            if new:
                try:
                    st = (tracker.get_task(o['task']) or {}).get('status') or ''
                except Exception:
                    st = ''
                if tracker.status_is(st, 'closed'):
                    jsonio.set_task_fields(o['task'], {'qaCovered': ['closed']})
                    continue
                jsonio.set_task_fields(o['task'], {'inTestDue': stamp()})
        due_h = util.fparam('deploy.inTestDueHours')
        due = sorted(t.get('task') for t in jsonio.read_tracking()['tasks'].values() if t and t.get('inTestDue') and (now - util.parse_at(t['inTestDue'])).total_seconds() / 3600 < due_h)
        swf = osp.join(paths.kit_path('deploys', create=True), 'intest-sweep.json')
        swj = jsonio.read_json(swf) or {}
        age_of = lambda k: (now - (util.parse_at(swj.get(k)) or clock.MIN)).total_seconds() / 60
        ob = util.fparam('deploy.opsyBeatMinutes')
        opsy = [b for b in util.read_json_files(paths.kit_path('board')) if (b.get('type') == 'opsy' or str(b.get('agent') or '').startswith('opsy')) and b.get('status') != 'left'
                and util.holder_alive(b) is not False and (not b.get('beat') or util.minutes_since(b['beat'], now) < ob)]
        lines, k = [], ''   # one intest job per round (supervise runs it detached under one job name)
        from _kit import steps
        off = opsy or not steps.step_on('steps.deploy.intestSweep')   # a live opsy, or the sweep leaf off: opsy's own inTest move only
        if not off and age_of('at') >= util.fparam('deploy.inTestSweepMinutes'):   # every task; due ones stay due
            k, a = 'at', []
        elif not off and due and age_of('dueAt') >= util.fparam('deploy.inTestRetryMinutes'):   # by name: the sweep's cursor may hold them as checked
            k, a = 'dueAt', ['-Task', ','.join(due)]
        if k:
            swj[k] = stamp()
            jsonio.write_atomic(swf, json.dumps(swj))
            lines = bounded('bossy', ['deploy', 'intest', '-Apply', *a])
        named = {ln.split()[1] for ln in lines if re.match(r'^(MARKED|MARK|KEPT|HELD|SKIP|LIVE|GONE|STALE)\s+\S+', ln)}
        waiting = {ln.split()[1] for ln in lines if re.match(r'^(WAIT\s+\S+|SKIP\s+\S+\s+not checked)', ln)}
        for t1 in due:
            if t1 in named and t1 not in waiting:   # an outcome that names it; not live yet: due until deploy.inTestDueHours
                jsonio.set_task_fields(t1, {'inTestDue': None})
        for l2 in lines:
            if l2.startswith('WATCH '):
                flag('WATCH', f'deploy intest: {l2[6:]}', 'Supervise runs it again next round.')
                continue
            m = re.match(r'^HELD\s+(?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:   # never moved on its own: said each round (a list with no inTest status: task_items.scope_watch MISSING ROLE)
                flag('WATCH', f"ON HOLD {m['t']}: {m['w']}", 'A person moves it; deploy intest moves it to in test once every MR and open subtask is live.')
                continue
            m = re.match(r'^MARKED\s+(?P<t>\S+)\s+in test \((?P<l>[^|]*?)\)\s*(\||$)', l2)
            if m:
                flag('INFO', f"auto-fixed: FIXED {m['t']}: -> in test, every MR live ({m['l']})", 'Tracker set to inTest; nothing to do.')
                continue
            m = re.match(r'^STALE (?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                flag('ACT', f"FIX DEPLOYED, STATUS STALE {m['t']}: {m['w']}", f"python -X utf8 bossy.py deploy intest -Apply -Task {m['t']}; still kept: python -X utf8 crafty.py tracker status {m['t']} inTest")
                continue
            m = re.match(r'^ERROR (?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                jsonio.set_task_fields(m['t'], {'inTestDue': stamp()})
                live = m['w'].startswith('could not set status')   # the probe passed; a tracker read error proves nothing
                flag('ACT' if live else 'WATCH', f"{'LIVE NOT IN TEST' if live else 'STATUS'} {m['t']}: {'every MR live, still promoted: ' if live else ''}{m['w']}",
                     f"python -X utf8 bossy.py deploy intest -Apply -Task {m['t']} (supervise retries next round)")
                continue
            m = re.match(r'^LIVE\s+(?P<t>\S+)\s+(?P<w>.*)', l2)
            if m:
                flag('ACT', f"LIVE NOT IN TEST {m['t']}: {m['w']}", f"python -X utf8 crafty.py tracker status {m['t']} promoted (its promote moves it to inTest: every MR is live); "
                                                                   f"still kept: python -X utf8 bossy.py deploy intest -Apply -Task {m['t']}")
                continue
            m = re.match(r'^WAIT\s+(?P<t>\S+)\s+(?P<w>[^|]*(not checked|timed out|UNKNOWN)[^|]*?)\s*(\||$)', l2)
            if m:
                flag('WATCH', f"STATUS {m['t']}: deployed state unknown: {m['w']}", 'Supervise checks it again next round; still unknown: python -X utf8 bossy.py deploy intest -Task <id> shows the probe (opsy kind status).')
    pc = osp.join(paths.kit_path('deploys', create=True), 'plan-cache.json')
    if within('deploy plan'):
        cache = jsonio.read_json(pc) if osp.exists(pc) else None
        plan_, asked, out_, from_ = None, None, [], None
        if not cache or util.minutes_since(cache.get('at'), now) is None or util.minutes_since(cache.get('at'), now) >= util.fparam('deploy.planCacheMinutes'):
            from_, asked = (cache or {}).get('asked'), stamp()
            out_ = bounded('bossy', ['deploy', 'plan', '-Json', '-TimeoutSec', int(util.fparam('deploy.planTimeoutSec'))])
            txt = '\n'.join(out_).strip()
            if re.match(r'^[\[{]', txt):
                try:
                    plan_ = [p for p in (json.loads(txt) if txt.startswith('[') else [json.loads(txt)]) if p]
                except ValueError:
                    plan_ = None
            if plan_ is None:
                for w in [l for l in out_ if l.startswith('WATCH ')]:
                    flag('WATCH', f'deploy plan: {w[6:]}', 'Kept the last good plan; supervise plans again next round.')
        if plan_ is not None:
            ra = [p for p in plan_ if p.get('status') in ('READY', 'ASK') and p.get('target')]
            cache = {'at': from_ or stamp(), 'ready': [f"{p['target']} ({len(_ls(p.get('mrs')))} MR(s))" for p in ra],
                     'ask': [f"{p['target']}: {len(_ls(p.get('mrs')))} MR(s) ({', '.join(b.get('mr') for b in _ls(p.get('mrs')))})" for p in plan_ if p.get('status') == 'ASK' and p.get('target') and _ls(p.get('mrs'))],
                     'mrsOf': {p['target']: [b.get('mr') for b in _ls(p.get('mrs'))] for p in ra}, 'autoDue': auto_due(plan_, from_ or stamp(), cache), 'held': (cache or {}).get('held'), 'condAsked': (cache or {}).get('condAsked'),
                     'outOfArea': _uniq([f"{b.get('mr')} ({len(_ls(b.get('outOfArea')))} file(s) outside its area)" for p in plan_ for b in _ls(p.get('mrs')) if _ls(b.get('outOfArea'))])}
        if asked and cache and plan_ is None and cache.get('asked') and not [l for l in out_ if l.startswith('WATCH ')]:
            asked = None
        if asked and cache:
            cache['asked'] = asked
            jsonio.write_atomic(pc, json.dumps(cache, indent=2, ensure_ascii=False))
        ask_age = int(util.minutes_since(cache.get('at'), now) or 0) if cache else 0
        ask_stale = f' (plan {ask_age} min old, refresh pending: plan again before asking)' if ask_age >= util.fparam('deploy.planCacheMinutes') else ''
        holds = deploy_holds(cache, pc, now, fold=auto_fix)
        for a in [a for a in _ls((cache or {}).get('ask')) if str(a).strip() and config.deploy_trigger(str(a).split(':', 1)[0].strip()) == 'ask']:
            h = holds.get(str(a).split(':', 1)[0].strip()) or {}
            env, stt = str(a).split(':', 1)[0].strip(), h.get('state')
            if stt in ('held', 'waiting', 'until', 'met', 'asked', 'unclear'):
                continue
            if stt == 'due':
                flag('ACT', f"DEPLOY RETRY {h['target']}: {h['why']}, wait {h['sid']} due since {util.hhmm(h['retry'])}",
                     f"Deploy {h['target']} again per its deploy rules (the busy check runs first); still busy: a new wait with its retry time (decide record -Gate deploy -Item {h['target']} -Question 'Deploy {h['target']} now?' -Answer 'wait: retry HH:mm' -Source chat).")
                continue
            if stt == 'go':
                pn = h.get('pin') or {}
                if pn.get('commit') and not _ls(pn.get('mrs')):
                    pt = f" pinned at {pn['commit']}: only MRs at or before it{f', never ' + ', '.join(h['out']) if h.get('out') else ''}, later ones need a new yes;"
                elif pn.get('pinned'):
                    pt = f" pinned{f' at ' + pn['commit'] if pn.get('commit') else ''}: covers {len(h.get('cov') or [])} MR(s) ({', '.join(h.get('cov') or [])}){'; not covered, a new yes: ' + ', '.join(h['out']) if h.get('out') else ''}"
                else:
                    pt = f", {str(a).split(':', 1)[1].strip() if ':' in str(a) else ''}"
                flag('ACT', f"DEPLOY GO {h['target']}: approved ({h['sid']}, {h.get('by')}){pt} not deployed",
                     f"Deploy {h['target']} now with that decision (opsy, bossy E5){f', deploy merge -Commit ' + pn['commit'] if pn.get('commit') else ''}{', only the MRs it covers' if pn.get('pinned') else ''}; no ask.")
                continue
            flag('ACT', f"DEPLOY ASK {a} merged, not deployed, window open{f' (new since hold ' + h['sid'] + ': ' + ', '.join(h['new']) + ')' if stt == 'ask' else ''}{ask_stale}",
                 f"python -X utf8 bossy.py deploy plan: show the batch, ask the owner ONCE, exactly 'Deploy {env} now?'; their yes: decide record -Gate deploy -Item {env} -Question '<that text>' -Source askuser, its id to opsy; after the deploy: deploy record -Env {env} -Mrs <refs>, then deploy intest -Apply.")
        for h in [h for h in holds.values() if h.get('state') == 'unclear']:
            flag('ACT', f"DEPLOY CONFIRM {h['text']}", f"Neither a clear yes nor a no: ask the person ONCE exactly '{h['ask']}' ('yes, deploy' always counts); record their words: decide record -Gate deploy -Item {h['target']} -Question '<that text>' -Answer '<their words>' -Source askuser|chat, its MRs in -Mrs, its commit in -Commit.")
        for h in [h for h in holds.values() if h.get('state') == 'met']:
            flag('ACT', f"DEPLOY ASK {h['target']}: {h['why']} (wait {h['sid']}), merged, not deployed",
                 f"python -X utf8 bossy.py deploy plan: show the batch, ask the owner ONCE, exactly 'Deploy {h['target']} now?'; their yes: decide record -Gate deploy -Item {h['target']} -Question '<that text>' -Source askuser, its id to opsy.")
        for d in [x for x in _ls((cache or {}).get('autoDue')) if isinstance(x, dict)]:
            lag = util.minutes_since(d.get('since'), now)
            if lag is None or lag < util.fparam('deploy.autoDueMinutes') or (holds.get(d.get('target')) or {}).get('state') not in (None, 'go', 'due'):
                continue   # an owner's no / wait / hold outranks the auto word (decide check)
            flag('ACT', f"AUTO DEPLOY DUE {d['target']}: {d.get('mrs')} merged MR(s) on {d.get('branch')} not deployed for {round(lag)} min",
                 f"Spawn opsy (kind deploy, trigger auto: the deploy.triggers standing word, no ask; {d.get('how') or 'deploy run -To ' + d['target']}, without -Decision) "
                 f"unless one is on the board for it; its deploy record clears this.")
    pcd = jsonio.read_json(pc) if osp.exists(pc) else None
    if holds is None:
        holds = deploy_holds(pcd, pc, now)
    pcd = pcd or {}
    age = int(util.minutes_since(pcd.get('at'), now) or 0) if pcd.get('at') else 0
    stale = f'; plan {age} min old, refresh pending' if age >= util.fparam('deploy.planCacheMinutes') else ''
    oa = [x for x in _ls(pcd.get('outOfArea')) if x]
    if oa:
        res.append({'info': f"deploy batch has OUT-OF-AREA MR(s): {', '.join(oa)} (bossy.py deploy plan lists the files; tell the owner before any deploy <env>)"})
    auto_t = {d.get('target') for d in _ls(pcd.get('autoDue')) if isinstance(d, dict)}
    for r in _ls(pcd.get('ready')):
        h = holds.get(re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(r))) or {}
        wait = 'trigger auto: AUTO DEPLOY DUE past deploy.autoDueMinutes' if re.sub(r'\s*\(\d+ MR\(s\)\)$', '', str(r)) in auto_t else "waits for a person's deploy <env>"
        res.append({'info': f"deploy {h['text']}" if h.get('state') in ('held', 'waiting', 'until', 'asked', 'unclear') else f"deploy ready: {r} ({wait}{stale})"})
    return res
