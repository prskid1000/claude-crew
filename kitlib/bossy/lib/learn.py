"""learn: record/inspect signals and LESSONS.md entries (with org role rules),
-Show; kitty's tools -Stats, -History, -Lesson / -When -Do -Why, -Bump [-Append], -Fixed, -Trim (LESSONS.md, the org layer's, LESSONS.local.md);
-Fixed <words> -Ref <sha>: the open signals holding <words> are fixed in kit (a retired row each).
A new LESSONS.md lesson from the live clone waits in .state/lessons-pending.jsonl (-Read shows it); -Fold (a kit worktree, /tidy) writes it in.
Usage: bossy.py learn -Skill <s> -Kind <k> -Text <t> | -Read -Skill <s>[,..] [-Phase] [-Project] [-Max] | -Show [-Last] | -Fold | kit-admin flags.
Exit codes: 0 ok · 1 -Bump / -Fixed matched not exactly one lesson, forget failed · 2 usage.
Sections: L16 lines · L35 read · L168 record · L184 admin · L406 verb"""
import json, os, re
import os.path as osp
from typing import Literal

from _kit import config, jsonio, log, os_, paths, proc
from bossy.lib import util


# ---- lines: LESSONS files as LF lines; '## <name>' sections as [start, end)
def lesson_lines(path):
    """Read recorded lesson lines."""
    t = jsonio.read_text(path) if osp.exists(path) else None
    return t.replace('\r', '').split('\n') if t is not None else []


def section(lines, name):
    """Find-KitLessonSection: (start, end) or None."""
    try:
        s = lines.index(f'## {name}')
    except ValueError:
        return None
    e = s + 1
    while e < len(lines) and not lines[e].startswith('## '):
        e += 1
    return s, e


# ---- read: learn -Read (lessons by scope + org role rules)
def _known():
    k = paths.KIT_DIR
    sk = [n for n in os.listdir(osp.join(k, 'skills')) if osp.isdir(osp.join(k, 'skills', n))] if osp.isdir(osp.join(k, 'skills')) else []
    ag = [osp.splitext(n)[0] for n in os.listdir(osp.join(k, 'agents')) if n.endswith('.md')] if osp.isdir(osp.join(k, 'agents')) else []
    return ['code', 'local', 'ship'] + sk + ag


def scope(lines, skill, phase='', project=''):
    """Select-KitLessonScope: '- [phase|..]' lines, '### title (<tags>)' blocks, '### Project: <p>' blocks."""
    phases = ('code', 'local', 'ship')
    see = [phase] + (['code'] if phase == 'local' else [])
    known = _known()
    projects = [p.strip() for p in (project or '').split(',') if p.strip()]
    keep, out = True, []
    for ln in lines:
        if ln.startswith('## '):
            keep = True
            out.append(ln)
            continue
        m = re.match(r'^### Project:\s*(.+?)\s*$', ln, re.I)
        mt = re.match(r'^### .*\(([^)]+)\)\s*$', ln)
        tags = [t.strip() for t in mt.group(1).split(',')] if mt else []
        if m:
            keep = not projects or util.has(m.group(1), projects)
        elif mt and tags and all(util.has(t, known) for t in tags):
            ts = [t for t in tags if not util.has(t, phases)]
            tp = [t for t in tags if util.has(t, phases)]
            keep = (not ts or util.has(skill, ts)) and (not tp or not phase or any(util.has(t, see) for t in tp))
        elif ln.startswith('### '):
            keep = True
        if not keep:
            continue
        mp = re.match(r'^- \[([a-z|]+)\] ', ln, re.I)
        if phase and mp and not [x for x in mp.group(1).split('|') if util.has(x, see) or not util.has(x, phases)]:
            continue
        out.append(ln)
    return out


def role_lines():
    """Read role definitions from org ROLES.md (applying {#id} block overrides from ROLES.local.md) plus ROLES.local.md."""
    org = lesson_lines(osp.join(config.org_dir(), 'ROLES.md'))
    mine = lesson_lines(osp.join(paths.KIT_DIR, 'ROLES.local.md'))
    ids = [m.group(1) for m in (re.search(r'\{#([\w.-]+)\}', x) for x in mine) if m]
    out, skip = [], False
    for ol in org:
        m = re.search(r'\{#([\w.-]+)\}', ol)
        if m:
            skip = util.has(m.group(1), ids)
        elif re.match(r'^(- |#|\|)', ol) or not ol.strip():
            skip = False
        if not skip:
            out.append(ol)
    return out + mine


def role_rules(skill, phase='', project=''):
    """Extract '## a, b' role rule sections applicable to skill (dropping blank lines)."""
    on, ro = False, []
    for rl in role_lines():
        m = re.match(r'^## (.+)$', rl)
        if m:
            on = util.has(skill, [x.strip() for x in m.group(1).split(',')])
        if on and rl.strip():
            ro.append(rl)
    ro = scope(ro, skill, phase, project)
    return f"(org rules for {skill}: org/ROLES.md < ROLES.local.md)\n" + '\n'.join(ro) if len(ro) > 1 else ''


def pending_file():
    """The main clone's .state/lessons-pending.jsonl: lessons the live clone records (its LESSONS.md stays clean for pulls); /tidy folds them."""
    return paths.kit_path('lessons-pending', kit=paths.main_clone())


def pending():
    """[{at, skill, lesson, project}] not yet folded into LESSONS.md."""
    out = []
    for line in lesson_lines(pending_file()):
        try:
            p = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(p, dict) and p.get('skill') and p.get('lesson'):
            out.append(p)
    return out


def _line(p):
    return '- ' + re.sub(r'^-\s*', '', p['lesson'].strip())


def show_lessons(skill, phase='', project='', max_=-1):
    """Show-KitLessons: per skill the most-hit lessons of each file (learn.readCap / -Max) + its org rules (each once per call)."""
    out, shown = [], set()
    pub = osp.join(paths.KIT_DIR, 'LESSONS.md')
    pub_txt = jsonio.read_text(pub) or '' if osp.exists(pub) else ''
    pend = [p for p in pending() if _line(p) not in pub_txt]   # folded and pulled: LESSONS.md shows it
    for sk in config.split_list([skill]):
        mine = [_line(p) for p in pend if util.has(p['skill'], [sk]) and (not project or not p.get('project') or util.has(p['project'], config.split_list([project])))]
        if mine:
            out.append(f'## {sk} (pending, /tidy folds them into LESSONS.md)\n' + '\n'.join(mine))
    for sk in config.split_list([skill]):
        for f in (pub, osp.join(config.org_dir(), 'LESSONS.md'), osp.join(paths.KIT_DIR, 'LESSONS.local.md')):
            L = lesson_lines(f)
            r = section(L, sk)
            if not r:
                continue
            lines = [x for x in L[r[0]:r[1]] if re.match(r'^(##|###|- )', x)]
            cap = max_ if max_ >= 0 else int(util.param('learn.readCap', 5))
            lines = scope(lines, sk, phase, project)

            def hits(i):
                m = re.search(r'\((\d+)[x×]\)\s*$', lines[i])
                return -int(m.group(1)) if m else -1
            drop = set(sorted((i for i, x in enumerate(lines) if x.startswith('- ')), key=lambda i: (hits(i), i))[cap:])   # equal hits: the section's top stays
            lines = [x for i, x in enumerate(lines) if i not in drop] + \
                ([f"({len(drop)} more, fewest hits: learn -Read -Skill {sk}{f' -Phase {phase}' if phase else ''} -Max 99)"] if drop else [])
            if any(x.startswith(('- ', '(')) for x in lines):   # headings alone carry no lesson
                out.append(('(local) ' if f.endswith('.local.md') else '' if f == pub else '(org) ') + '\n'.join(lines))
        head, keys, new = '', [], []
        for ol in [x for x in role_rules(sk, phase, project).split('\n') if x]:
            if ol.startswith('## '):
                head = ol
            keys.append(f'{head}\n{ol}')
            if keys[-1] not in shown:
                new.append(ol)
        shown.update(keys)
        if len(new) > 1:
            out.append('\n'.join(new))
    return out


# ---- record: one signal line
KINDS = 'friction | failure | defect-missed | false-positive | rule-violation | stale-env | flaky | idea | win'


def _show(last):
    f = paths.kit_path('signals', create=True)
    for line in [x for x in (lesson_lines(f) if osp.exists(f) else []) if x.strip()][-last:]:
        try:
            s = json.loads(line)
        except ValueError:
            continue
        at = util.parse_at(s.get('at'))
        ref = f" [{s['ref']}]" if s.get('ref') else ''
        print(f"{at.astimezone().strftime('%Y-%m-%d %H:%M') if at else '':16} {str(s.get('skill') or ''):<13} {str(s.get('kind') or ''):<15} {s.get('text')}{ref}")


# ---- admin: kitty's lesson audit/terms tools
def org_terms():
    """Combine orgTerms configured across all settings layers."""
    ls = config.layers()
    vals = ls.values() if isinstance(ls, dict) else [v for _, v in ls]
    out = []
    for v in vals:
        for t in ((v or {}).get('orgTerms') or []):
            if t and not str(t).startswith('<') and t not in out:
                out.append(t)
    return out


def vendor_lesson(text):
    """Flag vendor/stack terms matching lint-vocab.json or lessonOrg patterns."""
    voc = jsonio.read_json(osp.join(paths.KITLIB, 'bossy', 'lint-vocab.json'))
    if not isinstance(voc, dict):
        return False
    words = [w for fam in (voc.get('families') or {}).values() if isinstance(fam, dict) and fam.get('lesson') for w in (fam.get('words') or [])]
    return any(re.search(rf'(?<![\w-]){re.escape(w)}(?![\w-])', text, re.I) for w in words) or any(p and re.search(p, text, re.I) for p in (voc.get('lessonOrg') or []))


def _retro_since():
    m = paths.kit_path('last-retro')
    return util.parse_at((jsonio.read_text(m) or '').strip()) if osp.exists(m) else None


def _signals(f):
    out = []
    for line in lesson_lines(f):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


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


def _history(f, grep, last):
    pub, loc = osp.join(paths.KIT_DIR, 'LESSONS.md'), osp.join(paths.KIT_DIR, 'LESSONS.local.md')
    now_txt = '\n'.join(jsonio.read_text(p) or '' for p in (pub, loc) if osp.exists(p))

    def key(s):
        return re.sub(r'\s*\(\d+×\)', '', re.sub(r'\(fixed in kit\)\s*', '', re.sub(r'^-\s*', '', s))).strip()
    seen, rows, meta = set(), [], ''
    g = proc.run_exe('git', ['-C', paths.KIT_DIR, 'log', '--no-merges', '--date=short', '--format=KITLOG %ad %h', '-p', '--unified=0', '--', 'LESSONS.md'], timeout=60)
    for gl in (g.out.split('\n') if g.code == 0 else []):
        if gl.startswith('KITLOG '):
            meta = gl[7:]
            continue
        if not gl.startswith('-- '):
            continue
        s = gl[1:]
        k0 = key(s)
        if not k0 or k0 in seen or k0 in now_txt:
            continue
        seen.add(k0)
        rows.append(f'{meta} {s}')
    for j in [x for x in _signals(f) if x.get('kind') == 'retired']:
        k0 = key(str(j.get('text') or ''))
        if k0 not in seen:
            seen.add(k0)
            at = util.parse_at(j.get('at'))
            rows.insert(0, f"{at.astimezone().strftime('%Y-%m-%d') if at else ''} {j.get('skill')} {j.get('text')}")
    L = lesson_lines(loc)
    r = section(L, 'History')
    h = [x for x in L[r[0]:r[1]] if x.startswith('- ')] if r else []
    al = [x for x in rows + h if not grep or grep.lower() in x.lower()][:last]
    print('\n'.join(al) if al else 'no retired lessons')


def _admin(f, skill, lesson, project, fixed, bump, append, max_):
    pub, loc = osp.join(paths.KIT_DIR, 'LESSONS.md'), osp.join(paths.KIT_DIR, 'LESSONS.local.md')
    org_les = osp.join(config.org_dir(), 'LESSONS.md')
    org_on = osp.exists(org_les)
    if not skill:
        print('need -Skill <skill> with -Lesson / -Bump / -Fixed / -Trim')
        return 2
    key = bump or fixed or None
    org_word = bool(lesson) and (any(t.lower() in lesson.lower() for t in org_terms()) or vendor_lesson(lesson))

    def has(p):
        return bool(key) and osp.exists(p) and key in (jsonio.read_text(p) or '')
    in_org = org_on and has(org_les) and not has(pub)
    in_local = has(loc) and not has(pub) and not in_org
    tf = org_les if in_org or (org_on and (project or org_word) and not in_local) else loc if (project or org_word or in_local) else pub
    if tf == loc and not osp.exists(loc):
        with open(loc, 'w', encoding='utf-8', newline='') as fh:
            fh.write('# Kit lessons - org / project (LOCAL ONLY, never published)\nShape of LESSONS.md; learn -Read prints both.\n')
    if org_word and not project:
        print('org term: written to ' + (f'the org layer LESSONS.md (commit + push it: git -C {config.org_dir()})' if tf == org_les else 'LESSONS.local.md'))
    if lesson and tf == pub and not (bump or fixed) and not osp.isfile(osp.join(paths.KIT_DIR, '.git')):   # the live clone: a dirty LESSONS.md blocks its pull
        pf = pending_file()
        with jsonio.locked(pf):
            if any(p['skill'] == skill and p['lesson'] == lesson for p in pending()):
                print(f'lesson already pending for ## {skill}')
                return 0
            os.makedirs(osp.dirname(pf), exist_ok=True)
            with open(pf, 'a', encoding='utf-8', newline='\n') as fh:
                fh.write(json.dumps({'at': paths.kit_stamp(), 'skill': skill, 'lesson': lesson, 'project': project}, ensure_ascii=False) + '\n')
        print(f'lesson pending for ## {skill} ({osp.basename(pf)}; /tidy folds it into LESSONS.md; learn -Read shows it)')
        return 0
    rc = 0
    with jsonio.locked(tf):   # concurrent learners lost lines
        L = lesson_lines(tf)
        while L and L[-1] == '':
            L.pop()
        r = section(L, skill)
        if not r:
            at = L.index('## History') if '## History' in L else len(L)
            L[at:at] = [f'## {skill}', '']
            r = section(L, skill)
        moved = []

        def idx():
            return [i for i in range(r[0], r[1]) if L[i].startswith('- ')]
        if lesson:
            line = '- ' + re.sub(r'^-\s*', '', lesson.strip())
            if project:
                ph = f'### Project: {project}'
                p = max((i for i in range(r[0], r[1]) if L[i] == ph), default=-1)
                if p < 0:
                    L[r[1]:r[1]] = [ph, line]
                else:
                    L.insert(p + 1, line)
            else:
                L.insert(r[0] + 1, line)
            r = section(L, skill)
            print(f'lesson added to {osp.basename(tf)} ## {skill}')
        if bump:
            hit = [i for i in idx() if bump in L[i]]
            if len(hit) != 1:
                print(f'-Bump must match exactly one lesson line of ## {skill} (matched {len(hit)})')
                return 1
            s = L[hit[0]]
            if append:
                c = append.strip().rstrip('.')
                m = re.match(r'^(.*?)\.?(\s*\(\d+[x×]\))$', s)
                s = f'{m.group(1)}. {c}.{m.group(2)}' if m else f"{s.rstrip('.')}. {c}."
            m = re.search(r'\((\d+)[x×]\)', s)   # lessons are written with an ASCII x too
            L[hit[0]] = s[:m.start()] + f'({int(m.group(1)) + 1}×)' + s[m.end():] if m else f'{s} (2×)'
            print(f'lesson bumped in ## {skill}')
        if fixed:
            hit = [i for i in idx() if fixed in L[i]]
            if len(hit) != 1:
                print(f'-Fixed must match exactly one lesson line of ## {skill} (matched {len(hit)})')
                return 1
            moved.append(re.sub(r'^- (\(fixed in kit\) )?', '- (fixed in kit) ', L[hit[0]]))
            del L[hit[0]]
            r = section(L, skill)
        with open(tf, 'w', encoding='utf-8', newline='') as fh:
            fh.write('\n'.join(L) + '\n')
        if len(idx()) > max_:   # forget on cap: lowest hits, then oldest change (archived, forget --restore <id>)
            fg = proc.run_exe(proc.python_exe(), ['-X', 'utf8', osp.join(paths.KITLIB, 'bossy', 'kitbag.py'), 'forget', '--target', tf, '--section', skill,
                                                  '--to', str(max_), '--apply', '--json'], timeout=120)
            fl = (fg.out or fg.err).strip().split('\n')
            try:
                fj = json.loads(fl[-1])
            except ValueError:
                print(f"learn -Trim: kitbag.py forget failed: {' '.join(fl)}")
                return 1
            if fg.code == 1:
                print(f'learn -Trim: ## {skill} stays over {max_} (the rest is protected: owner lines, Decisions): fold some into a rule')
            moved += [str(x) for x in ((fj[0] if isinstance(fj, list) else fj).get('removed') or [])]
            L = lesson_lines(tf)
            r = section(L, skill)
        if moved:
            at = util.now().astimezone().strftime('%Y-%m-%dT%H:%M:%S')
            for x in moved:
                log.write_log('signals', '', {'at': at, 'skill': skill, 'kind': 'retired', 'text': x, 'ref': 'fixed' if fixed else 'trim', 'source': 'learn'})
        print(f"{osp.basename(tf)} ## {skill}: {len(idx())} lines (max {max_})" + (f'; retired {len(moved)} (learn -History lists them)' if moved else ''))
    return rc


def fix_signals(f, skill, words, ref):
    """learn -Skill <s> -Fixed <words> -Ref <sha>: a retired row per open signal of <s> holding <words> (tidy prep: kit-fixed; seen later: regression)."""
    if not skill:
        print('need -Skill <skill> with -Fixed <words> -Ref <sha>')
        return 2
    sig = _signals(f)
    done = {str(s.get('text')) for s in sig if s.get('kind') == 'retired'}
    hit = sorted({str(s.get('text')) for s in sig if s.get('skill') == skill and s.get('kind') != 'retired' and words in str(s.get('text') or '')} - done)
    if not hit:
        print(f'-Fixed -Ref: no open {skill} signal holds "{words}" (learn -Show lists them)')
        return 1
    ls = '\n'.join(f'  {t[:100]}' for t in hit)
    if len(hit) > 5:   # a short word would retire unrelated signals
        print(f'-Fixed -Ref: "{words}" is in {len(hit)} {skill} signals; use more of its words:\n{ls}')
        return 1
    for t in hit:   # the log's own time: later than the signals it retires
        log.write_log('signals', '', {'skill': skill, 'kind': 'retired', 'text': t, 'ref': f'fixed {ref}', 'source': 'learn'})
    print(f'{len(hit)} {skill} signal(s) marked fixed in kit ({ref}):\n{ls}')
    return 0


def _fold(f):
    """learn -Fold (/tidy, in its kit worktree): each pending lesson into this checkout's LESSONS.md, then off the pending file."""
    if not osp.isfile(osp.join(paths.KIT_DIR, '.git')):
        print('learn -Fold: run it from a kit worktree (W/kitlib/bossy/bossy.py), never the live clone')
        return 2
    on = proc.git(paths.KIT_DIR, 'show', 'origin/main:LESSONS.md').out or ''
    with jsonio.locked(pending_file()):   # a pending line leaves only once origin/main holds it: a refused push loses nothing
        rest = [p for p in pending() if _line(p) not in on]
        jsonio.write_atomic(pending_file(), ''.join(json.dumps(p, ensure_ascii=False) + '\n' for p in rest))
    have = jsonio.read_text(osp.join(paths.KIT_DIR, 'LESSONS.md')) or ''
    todo = [p for p in rest if _line(p) not in have]   # a rerun adds no duplicate
    bad = [p for p in todo if _admin(f, p['skill'], p['lesson'], p.get('project') or '', '', '', '', 40)]
    print(f'folded {len(todo) - len(bad)} pending lesson(s), {len(bad)} failed; each leaves the pending file once it is on origin/main')
    return 1 if bad else 0


# ---- verb: bossy.py learn
def learn(*, skill='', kind='', text='', ref='', source='agent', show=False, last: int = 30, stats=False, read=False, history=False, grep='',
          lesson='', when='', do='', why='', project='', fixed='', bump='', append='', trim=False, max_: int = None,
          phase: Literal['', 'code', 'local', 'ship'] = '', fold=False):
    """Record, query, lint, or promote signals and LESSONS.md rules (`bossy.py learn`)."""
    f = paths.kit_path('signals', create=True)
    if fold:
        return _fold(f)
    if fixed and ref:
        return fix_signals(f, skill, fixed, ref)
    if stats or history or lesson or when or fixed or bump or trim:   # the retro's tools (kitty, /tidy)
        if when or do or why:
            if not (when and do and why):
                print('learn: -When, -Do and -Why together')
                return 2
            lesson = f"{when.strip()} -> {do.strip().rstrip('.')} ({why.strip().strip('()')})"   # LESSONS.md shape
        ln = '- ' + re.sub(r'^-\s*', '', lesson.strip()) if lesson else ''
        if lesson and not re.match(r'^- \S.*? -> \S.*\((?!\d+[x×]\)).+?\)', ln):
            print('learn: a lesson is "<when> -> <do> (<why>)": -When -Do -Why render it')
            return 2
        if lesson and os_.prose_check('lesson', ln, warn_skip=True):
            print('learn: lesson refused: over the templates.md "Writing standards" lesson cap (warning above); shorten it')
            return 2
        if stats:
            return _stats(f)
        if history:
            return _history(f, grep, last)
        return _admin(f, skill, lesson, project, fixed, bump, append, 40 if max_ is None else max_)
    if show:
        return _show(last)
    if read:
        if not skill:
            print('usage: learn -Read -Skill <skill>')
            return 2
        util.emit(show_lessons(skill, phase, project, -1 if max_ is None else max_))
        return 0
    if kind and kind not in KINDS.split(' | '):
        print(f"learn: -Kind {KINDS} (not '{kind}')")
        return 2
    if not (skill and kind and text):
        print(f'need -Skill -Kind -Text (Kind: {KINDS}; or -Read, -Show; kit-admin: -Stats, -History, -When -Do -Why, -Bump, -Fixed, -Trim)')
        return 2
    if len(text) > 500:
        print(f'learn: -Text is {len(text)} chars, the limit is 500 (cut {len(text) - 500}+): keep what happened + what fixed it in one line; drop ids, paths, examples and a second cause')
        return 2
    log.write_log('signals', '', {'skill': skill, 'kind': kind, 'text': text, 'ref': ref, 'source': source})
    print(f'recorded ({skill}/{kind})')
    return 0
