"""Decide rules: owner decision patterns -> standing rule proposals, the owner's approval (one decide ask),
the rules store and its auto-answers (never deploy, data, prod or customer-visible)
(moved from outcomes.py; outcomes re-exports the names).
Usage: library of bossy.py verbs decide rules (standing_rules) and decide ask (ask_gap, standing_rule_answer,
set_standing_rule_answer); no CLI of its own. Exit codes: none (library); standing_rules returns the verb's code.
Sections: L21-123 patterns · L126-719 rules
"""
import datetime, getpass, json, os, re
import os.path as osp

from _kit import config, decisions, jsonio, locks, log, paths, proc
from _kit.clock import stored as _stamp
from _kit.config import uniq as _uniq
from _kit.fmt import value_text as _s
from bossy.lib import util
from bossy.lib.outcomes import (
    MIN, _at, _crew, _cut, _int, _json_files, _list, _out, _warn, overlap, owner_answers, word_set,
)


# ---- patterns: one topic, the same owner choice 3+ times, no contrary answer -> a standing rule proposal
RULE_NEVER_GATES = ['deploy', 'rollback', 'secret', 'data', 'close', 'merge', 'premerge', 'plan']
_NEVER_RX = None


def rule_never_rx():
    """$KitRuleNeverRx: words a question never gets a standing rule for (the kit's hard rule) + decide.neverAuto (an org's regex words)."""
    global _NEVER_RX
    if _NEVER_RX is None:
        extra = []
        for x in _list(config.setting('decide.neverAuto', [])):
            try:
                re.compile(x)
                extra.append(x)
            except re.error:
                _warn(f"decide.neverAuto '{x}' is no regex: skipped")
        words = ['prod(?!uct)\\w*', 'deploy\\w*', 'release', 'rollback', 'secret\\w*', 'credential\\w*', 'customer\\w*', 'client[- ]facing', '\\w+[- ](visible|facing)',
                 'tenant\\w*', 'migrat\\w*', 'backfill\\w*', 'delete\\w*', 'drop', 'truncate', 'purge', 'data'] + extra
        _NEVER_RX = re.compile(r'(?i)\b(' + '|'.join(words) + r')\b')
    return _NEVER_RX


def topic_words(question):
    """Extract salient topic words from text."""
    q = re.sub(r'\([^)]*\)', ' ', _s(question))
    q = re.sub(r'\b[A-Za-z]+-\d+[a-z]?\b', ' ', q)
    q = re.sub(r'\b[0-9a-z_]*\d[0-9a-z_]*\b', ' ', q)
    return word_set(q)


def choice_words(answer):
    """Extract choice words, keeping short polarity terms (no, keep, all)."""
    s = _s(answer).lower()
    s = re.sub(r'\(recommended\)', ' ', s)
    s = re.sub(r'\((owner|by|via|standing)[^)]*\)', ' ', s)
    s = re.sub(r'^\s*[a-z0-9]{1,2}\s*[:.)]\s+', '', s)
    s = re.sub(r'\b(?:[de]-\d{14}\S*|(?:dec|envfix|debate)-[a-z0-9]+(?:-[a-z0-9]+)*)', ' ', s)
    s = re.sub(r"\b(don|doesn|didn|won|can|shouldn|wouldn|isn|aren|couldn)['’]?t\b|\bcannot\b", ' not ', s)
    stop = {'the', 'an', 'of', 'to', 'on', 'in', 'for', 'and', 'or', 'as', 'is', 'it', 'be', 'by', 'at', 'its'}
    return {m for m in re.findall(r'[a-z][a-z0-9-]+', s) if m not in stop}


def to_word_set(words):
    """words as a set of strings (a lone value: one word)."""
    return {str(x) for x in _list(words)}


def same_choice(a, b, min_=None):
    """Return True when the shorter answer's words lie in the longer one with matching polarity."""
    min_ = util.fparam('similarity.wordOverlap', None, 'sameChoice') if min_ is None else min_
    if not a or not b:
        return False
    neg = lambda s: any(x in ('no', 'not', 'never', 'none', 'without', 'dont', 'cant', 'wont', 'nothing', 'neither', 'skip') for x in s)
    if neg(a) != neg(b):
        return False
    return len([x for x in a if x in b]) / min(len(a), len(b)) >= min_


def rule_never_word(text):
    """The first never word of text, '' when none; 'tenant' / 'data' right after 'local' (the agent's own disposable env) is none."""
    t = _s(text)
    return next((m.group(0) for m in rule_never_rx().finditer(t)
                 if not (re.fullmatch(r'(?i)tenant\w*|data', m.group(0)) and re.search(r'(?i)(?<![\w-])local\s+$', t[:m.start()]))), '')


def rule_sensitive(gate, question):
    """Return True if text represents a rule-sensitive decision."""
    return gate in RULE_NEVER_GATES or bool(rule_never_word(question))


def _q(d):
    return _s(d.get('ask') or d.get('question'))


def decision_patterns(min_=None, topic=None, same=None):
    """Extract recurring decision patterns across logged answers."""
    min_ = int(util.fparam('decide.minMatches')) if min_ is None else min_
    topic = util.fparam('similarity.wordOverlap', None, 'topic') if topic is None else topic
    same = util.fparam('similarity.wordOverlap', None, 'sameChoice') if same is None else same
    groups = []
    for d in sorted(owner_answers(), key=lambda d: _at(d.get('at')) or MIN):
        w = topic_words(_q(d))   # ask: the bare question (no plain-words context)
        if len(w) < 2:
            continue
        hit = next((g for g in groups if g['gate'] == _s(d.get('gate')) and any(overlap(x, w) >= topic for x in g['words'])), None)
        if hit:
            hit['items'].append(d)
            hit['words'].append(w)
        else:
            groups.append({'gate': _s(d.get('gate')), 'items': [d], 'words': [w]})
    out = []
    for g in groups:
        if len(g['items']) < min_:
            continue
        ref = g['items'][-1]
        rw = choice_words(ref.get('answer'))
        agree = [x for x in g['items'] if same_choice(choice_words(x.get('answer')), rw, same)]
        if len(agree) < min_ or len(agree) != len(g['items']):   # one contrary answer: no pattern
            continue
        rq = _q(ref)
        out.append({'gate': g['gate'], 'question': rq, 'answer': _s(ref.get('answer')), 'evidence': [x.get('id') for x in g['items']], 'words': sorted(topic_words(rq)),
                    'auto': not any(rule_sensitive(_s(x.get('gate')), _q(x)) for x in g['items'])})
    return out


# ---- rules: proposals, the owner's approval (one decide ask), auto-answers, guidance lines
def read_standing_rules():
    """Read standing approval rules from state."""
    return [r for r in ((jsonio.read_state(paths.kit_path('standing-rules')) or {}).get('rules') or []) if r]


def person_id():
    """The person id: tracker.owner (any settings layer), git user.email, or the OS user; one home (kitbag migrate stamps rules with it)."""
    p = _s(config.setting('tracker.owner', ''))
    if not p:
        try:
            p = (proc.run_exe('git', ['-C', paths.KIT_DIR, 'config', 'user.email'], timeout=20).out or '').strip()   # param-ok: hang bound
        except Exception:
            p = ''
    if not p:
        p = getpass.getuser()
    return p.lower()


_QUOTED = re.compile(r"""\\?"[^"]*"|“[^”]*”|‘[^’]*’|`[^`]*`|(?<!\w)'(?:[^'\n]|(?<=\w)'(?=\w))*'(?!\w)""")
_NOT_WAIVE = re.compile(r"(?i)(?:\b(?:no|not|never|cannot|without|nor|refus\w*|reject\w*|against|avoid|forbid\w*|wrong|remove|delete|stop (?:trying|asking)|if|once|unless|until|when|after|whether|who|why|wrote|says?|said"
                        r"|asks?|asked)\b|n['’]?t\b).*(?<!\bso )(?:\bwaive\b|(?<!rule-)review-only)"
                        r"|(?:\bwaive\b|(?<!rule-)review-only)[^,;(]*?(?:\b(?:is|was|are|be)\s+not\b|n['’]t\b|\bnot (?:ok|allowed|now|yet|given|wanted)\b)")
_ID = r'(?:[A-Za-z]{1,4}-)?[A-Za-z]{1,2}\d{1,3}'
_PROOF = r'(?:tests?|testing|proof|screens?|(?:goal|check|case)s?|loop|matrix|verification|runs?|repro)'   # what a local or goal waiver is about
_OTHER = r'(?:unit|person|lint|build|CI|review|staging|deploy\w*|release|approval|design|migration|security|merg\w*|specs?|plan|docs?|fee|charge|tax|settings?|tenant|page|data|but|not|no|only|run|keep|for|of|on|or|if)'
_END = r"(?=\W*$|\s*[,;:(.?!/+]|\s+[-–—]|\s+(?:for|on|of|in|and|to|with|by|as|because|so|at)\b|\s+%s\b)" % _ID
_NOUNS = r"(?:(?!%s\b)[\w/'-]+(?:,\s+|\s+)(?:and\s+(?=%s\b))?){0,6}?" % (_OTHER, _ID)
_ORDER = (r"(?i)(?:(?:^|[:;,(/-]\s*|\b(?:yes|yeah|ok|okay|please|pls|just|so|then|let['’]?s|(?<!did )(?:we|I))\s+|\b(?:should|shall|can|could|may|do|will) (?:we|you|I) (?:please )?|\b(?:ok|okay|fine) to )waive\s+"
          r"(?:%s)|^\W*(?:A\W+)?(?:yes\W+)?review-only\b)")   # the word as an order or an ask, never a mention
_ORDERS_LOCAL = re.compile(_ORDER % rf"{_NOUNS}local(?:ly)?(?:{_END}|\s+{_NOUNS}{_PROOF}{_END})")
_ORDERS_GOAL = re.compile((_ORDER % rf"{_NOUNS}(?:{_PROOF}|{_ID}){_END}") + r'|^\W*(?:proof waiver:\s*accept|record a proof-gate word for)\b')   # a goal's waiver names its proof, screens or id
_GOAL_ID = re.compile(rf'(?<!\w){_ID}(?!\w)')
# the kinds of clause a waiver may hold: any other clause makes it no clear one (asked again)
_YES = (r"(?:yes|yep|yeah|yup|y|ok|okay|sure|approved?|agreed|go ahead|go for it|go|fine|correct|proceed|do it|record proof word|skip(?: it| (?:the )?(?:local )?(?:tests?|testing))?(?!\s+\w)|I (?:approve|agree)|accept(?:ed)?|allow(?:ed)?|confirmed|sounds good"
        r"|no (?:problem|worries|objection)s?|(?:no need to|do not|don['’]?t) (?:test|run)(?: (?:it|this|them|anything|locally))?(?=\W*$|\s*[,;.]|\s+(?:just|today|please|and|then)\b))")
_WITH = r"(?:no need(?: to wait| for it)?(?! (?:to|for)\b)|not (?:needed|worth it)|good|great|perfect|by default|default|recommended|(?:for|to) (?:all|today|both)|please|thanks|all|now|then|and|just|so|owner:?)"   # goes with a yes, says none itself
_GO = re.compile(rf"(?i)^\W*(?:(?:{_WITH})\b\W*)*(?:(?P<yes>{_YES})\b\W*)?(?:(?:{_YES}|{_WITH})\b\W*)*")
_SKIPS = re.compile(r"(?i)^(?:for (?P<scope>[\w ]{1,30}?) )?(?:(?:no need to|do not|don['’]?t|skip) (?:(?:run|do|test|any|the|it|this|them|screen|env) )*(?:(?:test|run|do|it|this|them) locally|local (?:(?:env|screen) )?(?:tests?|testing|loop|checks?|proof))"
                    r"|(?P<goal>skip (?:(?:all|the|any|local|screen|UI) )+(?:tests?|testing|checks?|proof)))(?: (?:today|please|at all))?\W*$")   # the order in other words
_SOURCE = re.compile(r"(?i)^(?:(?:the|a|your|owner|standing|same|as|per|recorded|word|for|askuser|chat|rules?|overnight|(?:rule|dec)-[\w-]+|14z\w+|[\d:.-]+|and|of)(?:[\s/+:]+|$))+$"
                     r"|^no user sees it unchecked$|^[A-Z]{1,2}\d{1,3} closed as not a bug\b|^no local [\w /]*\btests? unless the owner (?:says|asks)$|^(?:there is )?no (?:local )?(?:lane|env|time)(?: (?:is )?(?:free|up))?$")   # who said it, or why there is no local one
_ELSEWHERE_WORDS = set("""merge merging merges merged on unit units tests test tested testing specs spec review reviews reviewed ci and a an the person people checks check checked checking screens screen it them this staging
 after deploy deploys deployed deployment release then so user sees unchecked directly continue promote promot mrs mr code create now just run is passed pass passes green pipeline proof continue""".split())
_HOLDS = re.compile(r"(?i)\b(?:only|but|first|yet|unless|until|if|once|when|after|wait|later|not|no|never|or|pending|provided|assuming|except|keep|hold|run|lane|phone|B|don['’]?t|(?:test|check) (?:it|them|this|the))\b")   # in a clause of free words
_WHY = re.compile(r"(?i)^(?:(?:it is|it['’]s|this is) )?(?:needed|urgent|due|no time|short on time)\b(?: (?:today|now|tonight|tomorrow|asap|on|staging|within|in|an?|\d+|hrs?|hours?|min(?:ute)?s?))*$"
                  r"|^(?:[\w ]+ )?stop testing(?: part)?(?: for)? today$|^just \w+ code in one go\W*$|^for all (?:the )?remaining (?!.*\b(?:but|except|not|without|minus|besides)\b)[\w ]{1,20}$")   # why it is waived, before the order
_ASIDE = re.compile(r'(?i)^(?:(?:the )?(?:standing rule|owner|same as|proof word|askuser|overnight|(?:dec|rule)-)|[\w/-]*!\d+$)')   # brackets that say who or which MR
_LIMITS = re.compile(r"(?i)(?<!-)\b(?:only|but|except|first|run|always|then|not|until|once|after|wants|needs|needed)\b(?!-)|:\s*no\W*$|\bfor (?:the )?(?:web|app|phone|mobile)\b|\b(?:tests?|checks?) (?:it|them|this)\b")   # what makes such a bracket a condition
_PLAIN = set("the a it them this that these those all any both everything local locally screen screens ui env browser test tests testing proof check checks goal goals case cases loop matrix run item items ones task now today please too and for of remaining".split())


def _elsewhere(c, question):
    """A clause on the other checks (merge, unit, CI, review, a person on staging): only its known words, a test or screen only with who or where."""
    if re.search(r'(?i)^(?:so )?a person checks?\b.*\bon (?:[\w-]+-)?staging\b', c):
        return not _HOLDS.search(c)
    if re.match(r'(?i)(?:for|on|to|at|in|with|continue (?:the )?check\w*)\b', c):   # "approved for staging": what the yes is for
        return False
    words = re.findall(r"[\w'’-]+", re.sub(r'(?i)\bCI if green\b', 'CI', c).lower())
    asked = set(re.findall(r"[\w'’-]+", question.lower())) if 'staging' in c.lower() or 'person' in c.lower() else set()
    return bool(words) and all(w in _ELSEWHERE_WORDS or re.match(rf'(?i)(?:\d+|unit-[\w-]+|\w+-staging|{_ID})$', w) or w in asked and not re.match(r'(?i)(?:local\w*|lane|phone|if|when|once|until|first|before|but|not|only|or)$', w) for w in words) and bool(
        re.search(r'(?i)\b(?:\w+-)?(?:staging|merg\w*|CI|units?|specs?|reviews?|person|deploy\w*|promot\w*|continue|MR)\b', c)) and not re.search(r'(?i)\bafter (?!(?:the )?(?:deploy|merge|release|review))', c) and (
        not re.search(r'(?i)\b(?:tests?|testing|screens?|checks?|run|proof)\b', c) or bool(re.search(r'(?i)\b(?:\w+-)?staging\b|\bperson check|\bunit\b|\bspecs?\b|\bCI\b', c)) and not re.search(
            r'(?i)(?:\b(?:and|with|then)\b|[+&/,])\s*(?:the |check )?(?:tests?|screens?|checks?|run)\b', c) and (not re.search(r'(?i)\bscreens?\b', c) or bool(re.search(r'(?i)staging\b|\bperson\b', c))))


def _said(text):
    """The statements and the questions of a text, quoted words dropped (quotes round the whole text are not a quote)."""
    text = re.sub(r"""(?s)^\s*(["'])((?:(?!\1).|(?<=\w)\1(?=\w))*)\1\s*$""", r'\2', text)
    parts = [p.strip() for p in re.split(r'(?<=[.?!])\s+|\n', _QUOTED.sub(' ', text)) if p.strip()]
    return [p for p in parts if not p.endswith('?')], [p for p in parts if p.endswith('?')]


def waives_local(question, answer, options=(), rule=False, goal=False):
    """True only when an answer clearly waives the local proof: the one matcher of the gates that ask for it (decide check marks its WORD line).
    The answer orders it, or is a bare go to a question that asks for it; a question, a negation, a condition or quoted text never counts, and
    a go with a word it does not know is no waiver (asked again); a label or key says only its own words, and goal ids must be the asked ones.
    options: a bare key counts as its label. rule: the answer is the text of an approved local-waiver rule, so any text but a refusal is the go.
    goal: a waiver of one goal's or case's proof (screens, UI proof, T1), which need not say local."""
    orders, about = (_ORDERS_GOAL, rf'(?i)\b(?:UI|{_PROOF})\b|review-only') if goal else (_ORDERS_LOCAL, rf'(?i)\blocal(?:ly)?\b.*\b{_PROOF}\b|\b{_PROOF}\b.*\blocal(?:ly)?\b|(?<!rule-)review-only')
    options = options or ()
    if not isinstance(options, (list, tuple)) or any(not isinstance(o, dict) for o in options) or not answer.strip():
        return False
    answer = re.sub(r"(?i)^(\W*(?:do not|don['’]?t) test\b[^?]*)\bright\?", r'\1', answer)   # "dont test anything ... right?": an order, no question
    pick = re.match(r'(?i)^\W*(\w)(?:\W*$|[:.)]\s)', answer)
    label = next((_s(o.get('label')) for o in options if pick and _s(o.get('key')).upper() == pick[1].upper()), '')
    says_it = lambda x: bool(re.search(r'(?i)\bwaive', x)) and not _NOT_WAIVE.search(x)
    taken = label or ('' if says_it(answer) or not options else _s(options[0].get('label')))
    if taken and not says_it(taken) and any(says_it(_s(o.get('label'))) for o in options):   # another option is the waiver
        return False
    if label and not re.search(r'(?i)\bwaive', answer):   # "A" or "A: ok": the label is what was picked
        if re.match(r'(?i)\W*(?:do it|go)\b', label):   # the thing done is the other option's opposite, unnamed
            return False
        answer = label.rstrip(' .;,') + ('; ' + answer[pick.end():] if answer[pick.end():].strip() else '')
    answer = re.sub(r"(?i)^\W*(?:the )?(?:lane|env)\b[^,;.?]*(?:\bnot\b|n['’]?t\b|\bnever\b|\bdown\b)[^,;.?]*,\s*(?=waive\b)", '', answer)   # why there is no lane, then the order
    q_says, q_asks = _said(re.sub(r'\([^()]*\)', ' ', question))
    q = ' '.join(q_asks or q_says)
    if any(_NOT_WAIVE.search(s) for s in _said(answer)[0]) or re.match(r'(?i)^\W*(?:can|could|should|shall|may|do) (?:we|I|you)\b', answer):
        return False
    asks_it = [s for s in q_asks or q_says if orders.search(s) and not _NOT_WAIVE.search(s)]
    if rule:
        return bool(asks_it) and not re.match(r'(?i)^\W*(?:A\s*[:.)]\s*)?(?:B(?=\W|$)|(?:no(?! local)|wait|declin\w*|deni\w*|nope|nah|never|keep|run|hold|stop|not|refus\w*|reject\w*|cancel\w*|revok\w*|(?:please )?(?:run|test)|always)\b)', answer) and not re.search(r'(?i)\b(?:(?<!review-)only|but|except|must|not for)\b', answer)
    if re.search('[👎❌🚫⛔]', answer) or re.match(r'(?i)^\W*(?:no need(?! to (?:test|run|do)\b)|not (?:needed|worth it))\b', answer):   # "no need, do it": no need of what?
        return False
    whole = re.sub(r'''(?s)^\s*(["'])(.*)\1\s*$''', r'\2', answer)
    asides = re.findall(r'\(([^()]*)\)', answer) + [x.strip('\\"“”‘’`\'') for x in _QUOTED.findall(re.sub(r'\([^()]*\)', ' ', whole))]
    if any(not (_SOURCE.match(p) or _GO.fullmatch(p) or _ASIDE.match(p) and not _LIMITS.search(p) or _elsewhere(p, question)) for p in (x.strip() for x in asides) if p):   # "yes (web only)"
        return False
    says, asks = _said(re.sub(r'\([^()]*\)', ' ', answer))
    if asks or not says:
        return False
    thing = (re.search(r'(?i)\bwaive\b.*?(?=\b(?:and )?merg|;|$)', q) or [q])[0]
    many = re.search(r'(?i)\b(?:and|or|both|plus|as well as)\b|[,+&]|\w/\w', thing)   # asked about two things: naming one of them is a part
    known = _PLAIN | set(re.findall(r"[\w'’-]+", (' '.join(_GOAL_ID.findall(q)) if many else q).lower()))
    fits = lambda part: all(w in known and not re.match(rf'(?i){_OTHER.replace("|for|of", "")}$', w) for w in re.findall(r"[\w'’-]+", part.lower()))   # no scope, thing or condition the question did not name
    yes, order, ids, before = False, False, [], False
    for c in [c.strip() for c in re.split(rf'(?:[,;.]\s+(?!(?:and\s+)?{_ID}(?:\s*[,;]|\s+and\b|\W*$))|:\s+|\s+[-–—]+\s+|[.,;:]$|\s+(?:and|then)\s+(?=(?:continue|merg|review|promot)))', re.sub(r'(?i)^\W*A(?:[:.)]\s+|\s*$)', '', '. '.join(says))) if c.strip()]:
        go = _GO.match(c)
        rest = c[go.end():].strip()
        yes = yes or bool(go['yes'])
        waive = re.match(r"(?i)(?:let['’]?s |we |I )?(?:waived?\b(.*)|review-only(?: finish)?$)", rest)
        skip = _SKIPS.match(rest) or _SKIPS.match(c)
        if waive and (not fits(waive[1] or '') or re.search(rf'(?i)(?:\b(?:and|then|now|please)\b|[+&/])\s*(?:test|run|check)\b|{_ID}\s+(?:test|check)\s+{_ID}|\b(?:it|them|x)\s+(?:test|check|run)\b|\b(?:test|check|run)\s+(?:the|it|this|these|them|those|that)\b', waive[1] or '')):
            return False
        if waive and before and not orders.search(rest):   # "Ian: waive it"
            return False
        if waive:
            order = True
            ids += _GOAL_ID.findall(waive[1] or '')
            asks_it = asks_it or [s for s in [rest] if waive[1] and orders.search(s)] or [s for s in q_asks or q_says if re.search(about, s) and not _NOT_WAIVE.search(s)]
        elif skip and (goal or not skip['goal'] or 'local' in rest) and fits(skip['scope'] or ''):
            order, asks_it = True, asks_it or [c]
            ids += _GOAL_ID.findall(skip['scope'] or '')
        elif rest and not _SOURCE.match(rest) and not _elsewhere(re.sub(r'(?i)\blane (?:\w+ )?proof\b', 'unit proof', rest) if order and goal and not re.search(r'(?i)\blocal', q) else rest, question):
            if order or yes or not _WHY.match(c):
                return False
            before = True   # words before the order ("needed today; waive ..."): an order must follow
        elif not order:
            ids += _GOAL_ID.findall(rest)
    if ids and {x.upper() for x in ids} != {x.upper() for x in _GOAL_ID.findall(thing)}:   # "waive T1" to a question about X, or about T1 and T2
        return False
    if order or not asks_it:
        return bool(order and asks_it)
    # a bare yes: the question asks only for the waiver, and the first option (what a yes takes) is no other choice
    return yes and not before and all(s in asks_it or re.match(r'(?i)not sure\b', s) for s in q_asks) and not re.search(r'(?i)\b(?:or|vs|versus|else|otherwise)\b|\b(?:and|then) (?:run|keep|hold|test)\b|\brun (?:it|them|the local)\b', ' '.join(asks_it)) and (
        not options or waives_local(question, _s(options[0].get('label')), (), False, goal))


def waiver_mark(rec, rule=False):
    """What an answered record clearly waives, as decide check's WORD line says it: 'waives local; ' (the local proof: every waiver gate),
    'waives proof; ' (a goal's or case's proof only: the goals doc) or ''."""
    args = _s(rec.get('question')), _s(rec.get('answer')), rec.get('options'), rule
    return 'waives local; ' if waives_local(*args) else 'waives proof; ' if waives_local(*args, goal=True) else ''


def local_waiver_rules():
    """Standing rule ids that waive a local proof: steps.dev.localWaiverRule (an id or comma list), else your approved auto rules whose
    question or answer waives the local proof, with no deploy / prod / data / customer word (2026-12-09: the key was unset, website items held)."""
    from _kit import steps
    named = [x.strip() for x in re.split(r'[,\s]+', _s(steps.step('steps.dev.localWaiverRule') or '')) if x.strip()]
    if named:
        return named
    from bossy.lib import deploy_supervise
    me = person_id()
    return [_s(r.get('id')) for r in read_standing_rules() if rule_in_force(r) and r.get('auto') and (not r.get('person') or _s(r['person']) == me)
            and _s(r.get('gate')) in ('', 'proof', 'other') and waives_local(_s(r.get('question')), _s(r.get('answer')))
            and not (re.match(r"(?i)^\W*(B:|(no|nope|nah|never|stop|hold|cancel(l?ed)?|not now)\b)", _s(r.get('answer'))) and not deploy_supervise.proceed_word(_s(r.get('answer')), _s(r.get('question'))))   # an owner 'no' (decide.NEG_RX; "don't test", "no need" waive)
            and not rule_sensitive(_s(r.get('gate')), _s(r.get('question'))) and not rule_never_word(_s(r.get('answer')))]


def drop_rules_md():
    """Delete the old rules/standing-rules.local.md: every session loaded it (owner dec-move-2 2026-12-23: rules reach a step through decide)."""
    md = osp.join(paths.KIT_DIR, 'rules', 'standing-rules.local.md')
    if osp.exists(md):
        os.remove(md)
        return True
    return False


RULE_LOG_FROM = '2027-01-03'   # rules approved before carry no approval line
_END_WORDS = (r'(?i)\b(?:until|till)\s+(?:the\s+)?(?:end\s+of\s+)?(?:(?:next|this|the)\s+)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|week|month|year|\d|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b)'
              r'|\b(?:this (?:week|month)|tonight|(?:for|only|just) today)\b|^\W*today\b')   # words that name when a rule ends (a condition like 'until green' does not)


def _day_ahead(s):
    """s is a date yyyy-mm-dd, today or later."""
    try:
        return bool(re.fullmatch(r'\d{4}-\d\d-\d\d', s)) and datetime.date.fromisoformat(s) >= util.now().astimezone().date()
    except ValueError:
        return False


def _rule_said(r):
    return {'rule': rule_words(r), 'gate': _s(r.get('gate')), 'auto': bool(r.get('auto')), 'pick': _s(r.get('pick')), 'until': _s(r.get('until'))}


def _log_rule(r):
    log.write_log('decisions-log', f"rule-{r['status']}", {'id': r['id'], 'by': r.get('approvedBy'), **_rule_said(r)})


def rule_in_force(r):
    """Approved; a newer one only when the decisions log's last line of it says so (a file written by hand has none)."""
    if r.get('status') != 'approved' or r.get('until') and str(r['until']) < util.now().astimezone().date().isoformat():
        return False
    if str(r.get('approvedAt') or '') and str(r['approvedAt']) < RULE_LOG_FROM:
        return True
    rows = jsonio.read_jsonl(paths.kit_path('decisions-log'), contains=_s(r.get('id')))
    x = next((x for x in reversed(list(rows)) if x.get('id') == r.get('id') and str(x.get('event')).startswith('rule-')), {})
    return x.get('event') == 'rule-approved' and all(x.get(k, '') == v for k, v in log.mask(_rule_said(r)).items())


def save_standing_rules(rules):
    """Write the rules store; no file in rules/ (drop_rules_md)."""
    jsonio.write_state(paths.kit_path('standing-rules', create=True), {'rules': list(rules)}, 1)
    drop_rules_md()


def guidance_lines(ask, context='', most=3):
    """decide ask on a question no rule answers: the owner's own approved rules on the same topic, best match first (never an answer)."""
    if ask.get('kind') != 'decision' or ask.get('item') == 'standing-rules':
        return []
    me, aw = person_id(), topic_words(f"{_s(ask.get('question'))} {context}")
    mn, hits = util.fparam('similarity.wordOverlap', None, 'ruleMatch'), []
    for r in read_standing_rules():
        if not rule_in_force(r) or r.get('gate') == 'practice' or (r.get('person') and _s(r['person']) != me):
            continue
        rw = to_word_set(r.get('words')) or topic_words(_s(r.get('text')) or f"{_s(r.get('question'))} {_s(r.get('answer'))}")
        sc = max(overlap(rw, aw), len([w for w in rw if w in aw]) / len(rw) if len(rw) >= 5 else 0)
        if sc >= mn:
            hits.append((sc, r))
    hits.sort(key=lambda x: -x[0])
    day = lambda r: f" of {str(r['approvedAt'])[:10]}" if r.get('approvedAt') else ''
    return [f"GUIDANCE {r['id']} (the owner's earlier word{day(r)}, no answer to this ask): {rule_words(r)}" for _sc, r in hits[:most]]


def find_standing_rule(rules, gate, words, min_=None):
    """the gate's rule whose words overlap words most (at least min_), else None."""
    min_ = util.fparam('similarity.wordOverlap', None, 'ruleMatch') if min_ is None else min_
    sc = [(r, overlap(to_word_set(r.get('words')), words)) for r in rules if _s(r.get('gate')) == gate]
    sc = sorted([x for x in sc if x[1] >= min_], key=lambda x: -x[1])
    return sc[0][0] if sc else None


_YES, _NO = {'yes', 'ok', 'okay', 'approve', 'approved', 'accept', 'sure', 'go', 'ahead', 'fine'}, {'no', 'not', 'reject', 'rejected', 'without', 'except', 'excluding', 'never', 'drop', 'skip', 'leave', 'out'}
_ALL, _FILL = {'all', 'both', 'everything', 'rest', 'others', 'other'}, {'please', 'the', 'rule', 'rules', 'only', 'just', 'to', 'for', 'is', 'are', 'do', 'it', 'them', 'of', 'with'}


def rule_verdicts(answer, ids):
    """{id: True approved | False rejected} of an answer to the rules ask; an id left out, or {} = not clear: it is asked again. Each part (a comma, and, but)
    gives its yes or no to the ids or the 'all' in it; ids alone (option C) approve those and reject the rest; one word it does not know: {}."""
    t = re.sub(r"""\s*=\s*["“'][^"”']*["”']""", ' ', _s(answer)).lower()
    for n in sorted(range(len(ids)), key=lambda n: -len(ids[n])):
        t = re.sub(rf'(?<![\w-]){re.escape(ids[n].lower())}(?![\w-])', f' #{n} ', t)
    t = re.sub(r'^\s*([abc])\s*(?:[:.),;]|$)', lambda m: {'a': 'yes all, ', 'b': 'no all, ', 'c': ''}[m[1]], t)
    t = re.sub(r"\b(?:approve |accept )?(?:none|nothing)\b", 'no all', re.sub(r"\bdon['’]?t\b", 'not', t))
    if '?' in t or re.search(r'\bnot\s+(?:all|both|everything|only|just)\b', t):
        return {}
    t = re.sub(r'\bbut\b(?=\s+(?:(?:the|rules?|for)\s+)*#\d+\s*(?:$|[,;.\n]|(?:and|or)\b))', 'except', t)   # 'all but x'; 'but x no' keeps its own no
    if re.search(r'(?<!no )(?<!reject )\b(?:all|both|everything|yes|approve|ok)\b[^#]*\bbut\s+(?:(?:the|rules?|for)\s+)*#\d+\s+(?:is\s+)?(?:yes|ok|okay|fine|sure)\b', t):
        return {}   # 'all but x ok': x too, or not x?
    out, rest, given, carried, bare = {}, None, False, None, []
    for part in re.split(r'[,;.\n·]+|\b(?:and|but)\b|(?=\b(?:not|except|without|excluding|reject)\b)', t):
        ws = re.findall(r"#\d+|[\w'’-]+", part)
        yes, no = ([i for i, w in enumerate(ws) if w in s] for s in (_YES, _NO))
        named, all_ = [ids[int(w[1:])] for w in ws if w[0] == '#'], any(w in _ALL for w in ws)
        if any(w[0] != '#' and w not in _YES | _NO | _ALL | _FILL for w in ws) or yes and no and yes[0] < no[0] or named and all_ or 'except' in ws and rest is False \
                or yes and no and (len(named) > 1 or not named and not all_) or named and not yes and not no and carried is not None and carried == rest:   # 'approve all, x': x too, or not x?
            return {}
        if not set(ws) - _FILL:
            continue
        v = False if no else True if yes or all_ else None
        given = given or v is not None and not (all_ and not yes and not no)
        if not named:
            if v is None or rest not in (None, v):
                return {}
            rest = v
        elif v is None and carried is None:
            bare += named
        for i in named:
            w = carried if v is None else v
            if w is not None and out.setdefault(i, w) != w:
                return {}
        if v is not None:
            first = next(i for i, w in enumerate(ws) if w in _YES | _NO | _ALL)
            carried = v if not named or first < next(i for i, w in enumerate(ws) if w[0] == '#') else None
    if bare and (given or rest is not None):   # 'x, y: no': whose no?
        return {}
    out.update({i: True for i in bare})
    if rest is None and out and all(out.values()):
        rest = False
    return out if rest is None else {**dict.fromkeys(ids, rest), **out}


def set_standing_rule_answer(ask_id, answer, by):
    """Apply an answer to the rules ask (rule_verdicts; `<id> = "<words>"` approves it with the owner's words); a rule with no clear verdict stays proposed and is asked
    again; approved practice rules are then applied (practice.apply: a note or setting) -> its lines."""
    f = paths.kit_path('standing-rules', create=True)
    with locks.locked(f):
        rules = read_standing_rules()
        mine = [r for r in rules if r.get('askId') == ask_id and r.get('status') == 'proposed']
        if not mine:
            return
        said, lines = rule_verdicts(answer, [_s(r.get('id')) for r in mine]), []
        for r in mine:
            if r['id'] not in said:
                r['askId'] = ''
                lines.append(f"RULE NOT CLEAR {r['id']}: the answer gives it no plain yes or no: asked again (or: decide rules -Approve {r['id']} | -Revoke {r['id']}, on the owner's word)")
            elif said[r['id']]:
                ed = re.search(rf'(?<![\w-]){re.escape(r["id"])}\s*=\s*["“\']([^"”\']+)["”\']', _s(answer))
                edit = {}
                if ed:   # the owner's words: a practice rule's note text; a decision rule's answer (guidance until re-proposed)
                    edit = {'text': ed.group(1).strip()} if r.get('gate') == 'practice' else {'answer': ed.group(1).strip(), 'auto': False, 'pick': ''}
                r.update(status='approved', approvedAt=_stamp(), approvedBy=by, person=person_id(), **edit)
                _log_rule(r)
            else:
                r['status'] = 'rejected'
                _log_rule(r)
        save_standing_rules(rules)
    if any(r.get('gate') == 'practice' for r in mine):
        from bossy.lib import practice
        lines += practice.apply() or []
    return lines


def env_blame_gap(text, diagnostic, d):
    """Return refusal text if an ask blames a lane or the environment, else ''."""
    env_word = r'(?:lanes?|emulators?|simulators?|avds?|local env(?:ironment)?)'
    cant = r"(?:can(?:no|['’])?t|can not|unable to|does(?: not|n['’]t) (?:support|work)|not supported|unsupported|not possible|impossible|no way to|could(?: not|n['’]t)|won['’]t|will not|fails? to|failed to|not able to|not available)"
    m = re.search(rf'(?i)\b{env_word}(?:\s+[\w-]+){{0,3}}?\s+{cant}\b|\b{cant}\b[^.;:]{{0,60}}\b(?:on|in|by|with) (?:the |a |an |this |our |any )?(?:[\w-]+ )?{env_word}\b(?=\s*(?:[,.:;?!)]|$))', _s(text))
    if not m:   # "in the lane list" is product talk
        return ''
    blame = m.group(0)
    fix_ids = [x.lower() for x in re.findall(r'(?i)\benvfix-[a-z0-9-]+', _s(diagnostic)) if osp.exists(osp.join(d, f'{x.lower()}.json'))]
    if len(_s(diagnostic).split()) >= 6 and fix_ids:
        return ''
    return (f'REFUSED decide ask: it blames the env ("{blame}"). An env failure is an ENV-FIX first, never a waiver: 1. check it (phoney.py status: caps and play on / off, '
            'the package state, the config, the device log); 2. bossy.py decide ask -Kind envfix -Question "<what fails + what you checked>" (kitty fixes it); 3. still a limit: '
            'ask again with -Diagnostic "<what was checked and found>; <that ENV-FIX id>". Not about the env: reword the question. Nothing was asked.')


def ask_gap(kind, context, question, opts, recommend, option_text, diagnostic, d):
    """Return decide ask refusal text if today/why, option effects, or a pick is missing, else ''."""
    if kind != 'decision':
        return ''
    opts = _list(opts)
    miss = []
    if not context and len(_s(question).split(' ')) < 15:
        miss.append('-Context "today: <what happens now, a short example>; why it comes up"')
    if len(opts) < 2:
        miss.append('two or more -Options')
    bad = [o for o in opts if not o.get('description') and len(_s(o.get('label')).split()) < 6]
    if bad:
        miss.append('each option "<key>: <label> — <its effect on users / business / cost / risk, plain words>" (a label under 6 words needs its effect: '
                    + '; '.join(f'"{_s(o.get("key")) + ": " if o.get("key") else ""}{_s(o.get("label"))} — <its effect>"' for o in bad) + ')')
    if not recommend:
        miss.append('-Recommend <key> (the default when the owner is not sure)')
    if miss:
        return f"REFUSED decide ask: missing {'; '.join(miss)}. Plain words; a technical term gets a one-line explanation. Nothing was asked."
    return env_blame_gap(f'{context} {question} {option_text}', diagnostic, d)


def standing_rule_answer(ask, rule_id='', context=''):
    """Return `(answer text, rule id)` when a pending ask matches an approved auto rule, else None."""
    if ask.get('kind') != 'decision' or ask.get('item') == 'standing-rules':
        return None
    qc = f"{_s(ask.get('question'))} {context}"
    if rule_sensitive(_s(ask.get('gate')), qc):   # a named rule that stays silent says why
        if rule_id:
            sw = f"gate {ask.get('gate')}" if _s(ask.get('gate')) in RULE_NEVER_GATES else f"the word '{rule_never_word(qc)}'"
            _warn(f'-Rule {rule_id}: {sw} makes this a deploy / prod / data / customer-visible ask, never answered by a rule: asking the owner')
        return None
    me = person_id()
    auto = [r for r in read_standing_rules() if rule_in_force(r) and r.get('auto') and (not r.get('person') or _s(r.get('person')) == me)
            and not rule_sensitive(_s(r.get('gate')), _s(r.get('question')))]   # another person's rule never answers here
    if rule_id and not any(r.get('id') == rule_id for r in auto):
        _warn(f'-Rule {rule_id} is no approved auto rule (decide rules lists them; guidance rules are never auto-answered)')
        return None
    aw = topic_words(ask.get('question'))
    mn = util.fparam('similarity.wordOverlap', None, 'ruleMatch')
    neg = r'(?i)\b(not|never|stop|don.?t|no longer)\b'
    cands = []
    for r in auto:
        if rule_id and r.get('id') != rule_id or (_s(ask.get('gate')) and _s(r.get('gate')) != _s(ask.get('gate'))):
            continue
        rw = to_word_set(r.get('words'))
        inn = len([w for w in rw if w in aw])
        cov = inn / len(rw) if len(rw) >= 5 else 0
        ov = overlap(rw, aw)
        ng = bool(re.search(neg, _s(ask.get('question')))) and not re.search(neg, _s(r.get('question')))
        if ng:
            cov = ov = 0
        sg = bool(_s(r.get('gate'))) and _s(ask.get('gate')) == _s(r.get('gate'))
        ok = (cov >= 0.5 or ov >= mn or (sg and bool(_s(r.get('pick'))) and not ng and bool(_list(ask.get('options'))))) if rule_id else False
        sc = max(ov, cov)
        if sc >= mn or ok:
            cands.append((r, sc))
    cands.sort(key=lambda x: -x[1])
    if not cands:
        if rule_id:
            rg = _s(next((r for r in auto if r.get('id') == rule_id), {}).get('gate'))
            _warn(f"-Rule {rule_id}: the question shares too few words with the rule's (decide rules shows it){f'; an ask of its gate passes -Gate {rg}' if rg and _s(ask.get('gate')) != rg else ''}; asking the owner")
        return None
    opts = _list(ask.get('options'))
    if not opts:
        r = cands[0][0]
        return f"{_s(r.get('answer'))} (standing rule {r['id']})", r['id']
    miss = []
    for r, _sc in cands:   # best match first; one that cannot pick an option passes to the next
        rw, fit = choice_words(r.get('answer')), []
        for o in opts:
            hd = re.split(r' - | — |;', _s(o.get('label')))[0]
            ow = choice_words(hd)
            ok = (bool(re.search(r['pick'], hd)) and not re.search(r'(?i)^\W*(no|not|never|don.?t|skip|cancel)', hd)) if r.get('pick') else same_choice(ow, rw)
            if ok:
                fit.append((o, overlap(ow, rw)))
        fit.sort(key=lambda x: -x[1])
        if fit and (len(fit) == 1 or fit[0][1] > fit[1][1]):
            break
        miss.append(f"{r['id']} ({'two options fit' if fit else 'no option makes its choice'})")
    else:
        _warn(f"standing rules match but none picks an option: {', '.join(miss)} (the coordinator sets one: decide rules -Rule <id> -PickRx '<regex of the wanted option label>')")
        return None
    with locks.locked(paths.kit_path('standing-rules')):
        rules = read_standing_rules()
        for x in rules:
            if x.get('id') == r['id']:
                x['used'] = _int(x.get('used')) + 1
        save_standing_rules(rules)
    return f"{_s(fit[0][0].get('key'))}: {_s(fit[0][0].get('label'))} (standing rule {r['id']})", r['id']


def rule_words(r):
    """One rule as text: the owner's words, or the question and its answer."""
    return f'"{r["text"]}" (owner words)' if r.get('text') else f'asked "{_s(r.get("question"))}" -> "{_s(r.get("answer"))}"'


def format_rules_ask(open_, max_words=70):
    """Format rule-approval ask questions within the decision-request cap (trimming quotes and listing trailing ids)."""
    cut = lambda s, n: _cut(s, n, words=True)
    each = [f"{r['id']}: \"{cut(r.get('text'), 30)}\" ({_s(r.get('scope'))}, {_s(r.get('n'))}x/{_s(r.get('days'))}d)" if r.get('gate') == 'practice' else
            f"{r['id']}: \"{cut(r.get('question'), 10)}\" -> \"{cut(r.get('answer'), 6)}\"{'' if r.get('auto') else ' [guidance]'} ({len(_list(r.get('evidence')))}x)" for r in open_]
    q = ''
    for n in range(len(each), 0, -1):
        rest = [r['id'] for r in open_[n:]]
        q = ('Approve (revocable; a rule answers matching asks, a practice item becomes a note): ' + ' · '.join(each[:n])
             + (f" · next ask: {', '.join(rest)}" if rest else ''))   # a practice item is shown whole or waits (its note is its text)
        if len(q.split()) <= max_words:
            break
    return q


def _new_name(kind, text, cap=20):
    """Generate a unique name for a task or log entry (crafty task_items)."""
    from crafty.lib import task_items
    return task_items.new_name(kind, text, cap=cap)


def _decide_ask(args):
    """Run `bossy.py decide ask` in a child process and return its stdout lines."""
    r = proc.kit_cmd('orch', 'decide', 'ask', *args, timeout=120)   # param-ok: hang bound
    return (r.out or '').splitlines()


def standing_rules(propose=False, approve='', revoke='', by='owner', json_=False, rule='', pick='', text='', until=''):
    """Run `bossy.py decide rules`, print its lines, and return the exit code."""
    f = paths.kit_path('standing-rules', create=True)
    show = rule_words
    if (text or rule and pick or approve or revoke) and (why := decisions.crew_why('decide rules')):
        print(why)
        return 1
    if until and not _day_ahead(until):
        print(f'decide rules: -Until {until} is no date from today on (yyyy-mm-dd)')
        return 2
    if text:   # owner 2026-11-30: a free-text rule (owner words): approved, guidance only (never auto-answers)
        if _crew(by):
            print("REFUSED decide rules: a standing rule is the owner's words; use -By owner (the coordinator relays them)")
            return 1
        if not until and re.search(_END_WORDS, text):
            print('REFUSED decide rules: the words name an end: give it as -Until yyyy-mm-dd (the last day the rule holds)')
            return 1
        with locks.locked(f):
            rules = read_standing_rules()
            tr = {'id': _new_name('rule', text, 20), 'status': 'approved', 'gate': '', 'question': '', 'answer': '', 'text': text, 'evidence': [], 'words': [], 'auto': False,
                  'approvedAt': _stamp(), 'approvedBy': by, 'recordedBy': decisions.caller()}
            if until:
                tr['until'] = until
            rules.append(tr)
            save_standing_rules(rules)
            _log_rule(tr)
        print(f"APPROVED {tr['id']}: {show(tr)} (revoke: decide rules -Revoke {tr['id']})")
        return 0
    if rule and pick:   # the regex an option label must match for this rule's choice
        if _crew(by):
            print("REFUSED decide rules: a pick is the owner's (or the coordinator relaying one); use -By owner")
            return 1
        try:
            re.compile(pick)
        except re.error:
            print(f'{pick} is no regex')
            return 2
        with locks.locked(f):
            rules = read_standing_rules()
            hit = [r for r in rules if r.get('id') == rule]
            for r in hit:
                ok = rule_in_force(r)
                r['pick'] = pick
                if ok:
                    _log_rule(r)
            if hit:
                save_standing_rules(rules)
        if not hit:
            print(f'no standing rule {rule}')
            return 1
        print(f'PICK {rule}: {pick}')
        return 0
    if revoke or approve:
        ids = config.split_list([x for x in (revoke, approve) if x])
        with locks.locked(f):
            rules = read_standing_rules()
            hit = [r for r in rules if r.get('id') in ids or (approve == 'all' and r.get('status') == 'proposed')]
            late = [r['id'] for r in hit if approve and not until and r.get('until') and not _day_ahead(str(r['until']))]
            if late:
                print(f"REFUSED decide rules: {', '.join(late)} ended: give a new last day, -Approve <id> -Until yyyy-mm-dd")
                return 1
            for r in hit:
                if revoke:
                    r.update(status='revoked', revokedAt=_stamp())
                else:
                    r.update(status='approved', approvedAt=_stamp(), approvedBy=by, **({'until': until} if until else {}))
                r['recordedBy'] = decisions.caller()
                _log_rule(r)
            if hit:
                save_standing_rules(rules)
        if not hit:
            print(f"no standing rule {', '.join(ids)}")
            return 1
        _out([f"{r['status'].upper()} {r['id']}: {show(r)}" for r in hit])
        if any(r.get('gate') == 'practice' for r in hit):   # approved: its note now; revoked: its note goes now
            from bossy.lib import practice
            _out(practice.apply())
        return 0
    if propose:
        with locks.locked(f):
            rules, added = read_standing_rules(), []
            for p in decision_patterns():
                have = find_standing_rule(rules, p['gate'], to_word_set(p['words']))
                if have:   # rejected / revoked stay so: the owner re-opens with -Approve
                    have['evidence'] = _uniq(_list(have.get('evidence')) + _list(p['evidence']))
                    continue
                r = {'id': _new_name('rule', p['question'], 20), 'status': 'proposed', 'gate': p['gate'], 'question': p['question'], 'answer': p['answer'],
                     'evidence': list(p['evidence']), 'words': list(p['words']), 'auto': p['auto'], 'proposedAt': _stamp(), 'askId': ''}
                rules.append(r)
                added.append(r)
            save_standing_rules(rules)
        from bossy.lib import practice
        open_ = [r for r in read_standing_rules() if r.get('status') == 'proposed' and not r.get('askId')][:practice.ASK_MAX]   # the rest join the next ask
        today = util.now().astimezone().strftime('%Y-%m-%d')
        asks = [d for d in _json_files('decisions') if d.get('item') == 'standing-rules']
        if open_ and not [d for d in asks if d.get('status') == 'pending' or ((_at(d.get('at')) or MIN).astimezone().strftime('%Y-%m-%d') == today)]:   # one ask a day
            q = format_rules_ask(open_)
            ask = _decide_ask(['-Run', 'learny', '-Agent', 'coordinator', '-Item', 'standing-rules', '-Context', 'you answered these questions the same way 3+ times, or worked this way on 2+ days', '-Question', q,
                               '-Options', 'A: approve all — each answers its future matches or loads as a note', 'B: approve none — all rejected, never asked again',
                               'C: approve only the ids I name (<id> = "<words>" puts it in my words) — the rest are rejected, never asked again',
                               '-Recommend', 'A', '-NoPublish'])
            m = re.search(r'DECISION (\S+)', ' '.join(ask))
            ask_id = m.group(1) if m else ''
            if ask_id:
                with locks.locked(f):
                    rules = read_standing_rules()
                    for r in rules:
                        if r.get('id') in [o['id'] for o in open_ if f"{o['id']}:" in q]:   # an 'also <id>' tail item was never shown: the next ask
                            r['askId'] = ask_id
                    save_standing_rules(rules)
            print(f"PROPOSED {len(open_)} standing rule(s) ({', '.join(o['id'] for o in open_)}): ask {ask_id}")
        elif added:
            print(f'PROPOSED {len(added)} standing rule(s): they join the next ask (one is pending)')
        return 0
    all_ = read_standing_rules()
    if json_:
        print(json.dumps(all_, ensure_ascii=False, indent=2))
        return 0
    if not all_:
        print('no standing rules (decide rules -Propose finds patterns)')
        return 0
    for r in all_:
        gate = f" [{r['gate']}]" if r.get('gate') else ''
        used = f" | used {r['used']}x" if r.get('used') else ''
        off = r.get('status') == 'approved' and not rule_in_force(r)   # ended, or no approval line for what it says now
        if r.get('until'):
            used += f" | until {r['until']}"
        if off and not (r.get('until') and str(r['until']) < util.now().astimezone().date().isoformat()):
            used += f" | no approval line for these words: decide rules -Approve {r.get('id')} when the owner says so"
        print(f"{'NOT IN FORCE' if off else _s(r.get('status')).upper()} {r.get('id')}{gate}: {show(r)}{'' if r.get('auto') else ' (guidance)'} | evidence {', '.join(_s(x) for x in _list(r.get('evidence')))}{used}")
    return 0
