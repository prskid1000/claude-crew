"""Ask bugs: ONE open QA collector [Bug] per ask, failed-check rows of QA docs (moved from tracker.py; tracker re-exports the names).
Reads and writes the tracker through `tracker.<name>`, so its vendor state (tracker.TYPE) and test patches hold.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L15-202 ask bugs"""
import os.path as osp
import re

from . import tracker
from .jsonio import read_state, update_task_index, write_state
from .locks import locked
from .markdown import format_doc
from .paths import hash_text, kit_path, task_file


# ---- ask bugs: ONE open QA collector [Bug] per ask; a "[kit:bug:<key>]" section per source
def bug_norm(text):
    """unescaped, /<digits> -> /{id}, spaces folded, lower case."""
    t = re.sub(r'\\(.)', r'\1', str(text or ''))
    t = re.sub(r'/\d+(?=/|\b)', '/{id}', t)
    return re.sub(r'\s+', ' ', t).lower().strip()


def bug_sig_in(hay, sig):
    """Check whether whole signature token matches within text without partial line-number false positives."""
    q = bug_norm(sig)
    return len(q) >= 6 and bool(re.search(rf'(?<![\w.:-]){re.escape(q)}(?![\w/:-])', hay, re.I))


def defect_sigs(check):
    """Extract defect signature tokens (explicit signature, file:line, or URL paths) from finding row."""
    s = check.get('signature')
    if s:
        return [x for x in (str(v).strip() for v in (s if isinstance(s, list) else [s])) if len(x) >= 6]
    t = f"{check.get('observed') or ''} {check.get('cause') or ''}"
    fl = [m.group(0) for m in re.finditer(r'(?<![\w./\\:-])[\w./\\-]+\.(?P<x>[A-Za-z]\w{0,4}):\d+(?![\w/])', t)
          if not re.match(r'(?i)^(com|org|net|io|dev|app|co|uk|eu|local|internal|cloud|ai)$', m.group('x'))]
    urls = []
    for m in re.finditer(r'https?://[^/\s]+/[^\s)\]>"\'`]+', t, re.I):
        u = re.sub(r'[.,;:]+$', '', re.sub(r'#(?!/).*$', '', re.sub(r'\?[^#]*', '', m.group(0))))
        if not re.match(r'(?i)^https?://[^/]+/?$', u):
            urls.append(u)
    return list(dict.fromkeys(fl + urls))


def bug_collector(task):
    """Return True if task looks like a QA collector [Bug] ('— new defects (n)' or kit:bug marker)."""
    tt = re.escape(str(tracker.setting('tracker.bugCollectorTitle', 'new defects')))
    return bool(re.search(rf'[—-]\s*{tt}(\s*\(\d+\))?(:|\s*$)', str((task or {}).get('name') or ''), re.I) or
                re.match(r'^[^\r\n]*\\?\[kit:bug:[^\]\r\n]+?\\?\][ \t]*(\r?\n|$)', str((task or {}).get('description') or '').lstrip(), re.I))


def qa_bug(task):
    """A QA run's collector [Bug] (section key qa-...), not a watch one: its parent gets no delivery or triage (owner 2026-12-18)."""
    return bug_collector(task) and '[kit:bug:qa-' in str((task or {}).get('description') or '').replace('\\', '')


def key_file(key):
    """The record key -> task of `tracker create -Key` and `tracker bug -Key`: one file, so neither opens a second [Bug] for the other's."""
    name = re.sub(r'[^\w.-]+', '_', str(key))
    return osp.join(kit_path('published', create=True), (name if len(name) <= 150 else name[:140] + '-' + hash_text(name, 'SHA256')[:8]) + '_task.json')


def add_ask_bug(ask, key, name, head, defects, list_id='', assignee='', priority='2', task_id='', mine=False, single=False, area='', top=False):
    """Merge source defects into ask's open collector [Bug] under `[kit:bug:<key>]` (or create one) -> {id, url, action, duplicates};
    area: the naming key's <P>-<A> for a new bug (the tested task's)."""
    from .os_ import temp_dir
    ask = str(ask or '').strip('- ')
    if not ask and not top:   # owner 2026-12-09: a QA collector sits under the task it came from; top=True (tracker bug without -Parent, owner 2026-12-15): a top-level [Bug] in list_id / tracker.list
        raise ValueError('add_ask_bug: ask (the parent task) is required')
    if top and not ask:
        list_id = list_id or tracker.default_list(bug=True, product=area) or (tracker.tracker_repo() if tracker.TYPE in ('github', 'gitlab') else '')
        if not list_id and tracker.TYPE not in ('none', 'command'):   # a remote tracker: every trackerLists list read task by task, then no create (watchy-prod-14: 20 min)
            raise ValueError('tracker bug: no list for a top-level [Bug]: pass -List <id>, or set tracker.bugListByProduct / tracker.bugList (else tracker.list) in kit.local.json; nothing read')
    name = tracker.hook('bug_name')(name)
    given, key = str(key or ''), re.sub(r'[^\w.-]+', '_', str(key or '')).strip('_')   # given: the record's name, as `tracker create` has it
    if not key:
        raise ValueError('add_ask_bug: key (the section key) is required')
    if len(key) > 80:
        key = key[:70] + '-' + hash_text(key, 'SHA256')[:8]
    with locked(osp.join(temp_dir(), 'claude-kit-bug-' + re.sub(r'[^\w.-]', '_', ask or key))):
        def open_(i):
            if not i:
                return None
            tracker.clear_memo(i)
            v = tracker.get_task(i) or {}
            return v if v.get('name') and not tracker.status_is(str(v.get('status') or ''), 'closed') else None

        def wrote(i, sec):
            if not tracker.DRY:   # as rendered: what the live section has more is a person's
                update_task_index(str(i), lambda x: x.setdefault('bugText', {}).update({key: sec}))

        def put(bug):
            text = str(bug.get('description') or '').rstrip()
            ms = list(re.finditer(r'(?m)^[^\r\n]*\\?\[kit:bug:(?P<k>[^\]\r\n]+?)\\?\][ \t]*\r?$', text))
            lead = text[:ms[0].start()].rstrip() if ms else ('' if mine and bug.get('id') == task_id else text)
            secs = {}
            for j, m in enumerate(ms):
                end = ms[j + 1].start() if j + 1 < len(ms) else len(text)
                secs[m.group('k').replace('\\', '')] = text[m.start():end].rstrip()
            hay = bug_norm('\n'.join([lead] + [v for k, v in secs.items() if k != key]))
            new, dup = [], []
            for d in [d for d in defects or [] if d]:
                hit = next((s for s in (d.get('sig') or []) if bug_sig_in(hay, s)), None)
                if hit:
                    dup.append(f"{d.get('label')} (`{hit}`)")
                else:
                    new.append(d)
            groups = list(dict.fromkeys(str(d.get('group') or '') for d in new))
            sec = format_doc('bug-section', {'key': key, 'head': [str(h).rstrip() for h in ([head] if isinstance(head, str) else head or []) if h], 'dups': dup,
                                      'groups': [{'group': g, 'defects': [str(d.get('md') or '').rstrip() for d in new if str(d.get('group') or '') == g]} for g in groups]})
            if not bug.get('id'):
                return {'section': sec, 'duplicates': dup}
            r = {'id': bug['id'], 'url': tracker.url(bug['id']), 'action': 'updated' if task_id and bug['id'] == task_id else 'appended', 'duplicates': dup}
            base = ((read_state(task_file(bug['id'])) or {}).get('bugText') or {}).get(key)
            text, clash = tracker.merge_text(base, secs.get(key, ''), sec)
            if clash:   # a person's line is in the way: the new text goes beside it
                tracker.set_comment(bug['id'], key, sec)
                return {**r, 'textKept': f"text not changed, the new one is a comment (kind {key}): {'somebody edited lines it changes too' if base is not None else 'the kit has no record of who wrote these lines'}: {tracker.lost_lines(base, secs.get(key, ''), sec, clash)}"}
            secs[key] = text
            tracker.set_description(bug['id'], '\n\n'.join(([lead] if lead else []) + list(secs.values())))
            wrote(bug['id'], sec)
            return r
        bug = open_(task_id)
        if bug and not (mine or bug_collector(bug)):
            bug = None
        if not bug and ask and ask != '-' and not single:
            tracker.clear_memo(ask)
            for sb in (tracker.get_task(ask) or {}).get('subtasks') or []:
                if tracker.hook('bug_task')(sb) and not tracker.status_is(str(sb.get('status') or ''), 'closed'):
                    v = open_(sb.get('id'))
                    if v and bug_collector(v):
                        bug = v
                        break
        if not bug and top and not ask:
            bug = open_((read_state(key_file(given)) or {}).get('id'))
        if not bug and top and not ask:   # no ask, no record here: the open collector of this key in the list; only rows with the title's stem are read (a '(+n more)' title is no new [Bug])
            stem = bug_norm(re.sub(r'^\s*(\[[^\]]*\]\s*)+|\s*\(\+\d+ more\)\s*$', '', name))
            for sb in tracker.get_tasks(list_id, '') or []:
                if tracker.hook('bug_task')(sb) and stem in bug_norm(str(sb.get('name') or '')) and not tracker.status_is(str(sb.get('status') or ''), 'closed'):
                    v = open_(sb.get('id'))
                    if v and f'[kit:bug:{key}]' in str(v.get('description') or '').replace('\\', ''):
                        bug = v
                        break
        def record(i):
            if top and not ask and not tracker.DRY and (read_state(key_file(given)) or {}).get('id') != i:
                write_state(key_file(given), {'key': given, 'id': i})
        if bug:
            record(bug['id'])   # found by its mark (older, or opened on another machine): `tracker create` finds it too
            return put(bug)
        s0 = put({'id': None, 'description': ''})
        mk = lambda why='': tracker.new_task(list_id, name, s0['section'], ask, assignee, priority, why, area=area)
        try:
            t = mk()
        except Exception as e:
            m = re.search(r'possible duplicate of (\S+)', str(e))
            if 'UNKNOWN: the duplicate check failed' in str(e):
                t = mk('ask bug: duplicate check unavailable')
            elif m:
                rid = m.group(1)
                b2 = open_(rid)
                if b2 and bug_collector(b2) and tracker.hook('same_area')(b2, ask):
                    return put(b2)
                if b2 and tracker.hook('bug_task')(b2) and tracker.hook('same_area')(b2, ask):   # a person's open bug: his text stays
                    tracker.set_comment(rid, key, s0['section'])
                    return {'id': rid, 'url': tracker.url(rid), 'action': 'commented', 'duplicates': []}
                t = mk(f'ask bug: the related task {rid} is closed or not a QA collector')
            else:
                raise
        if t and t.get('id'):
            wrote(t['id'], s0['section'])
            record(t['id'])
            return {'id': t['id'], 'url': t.get('url') or tracker.url(t['id']), 'action': 'created', 'duplicates': []}
        return None


def failed_checks(texts):
    """Extract failed check rows [{id, screen, saw}] from QA summary markdown text; one row per id + title (two defects
    under one id on other screens both stay; an older re-test of the same one does not)."""
    seen, out = set(), []
    key = lambda c: (c['id'], re.sub(r'\s*\([^()]*\)$', '', c['screen']).strip().lower())
    for tx in texts or []:
        cur, sect = None, ''
        for line in re.split(r'\r?\n', str(tx or '')) + ['## end']:
            if re.match(r'^##\s+[^#]|^###\s+\S+\s+[—-]\s+', line):
                if cur and key(cur) not in seen and not (re.match(r'(?i)^##\s+Untested', sect) and cur.get('nt')) and \
                        not re.search(r'(?i)\((PASS|NOT TESTED|PENDING|OUT OF SCOPE)\b.*\)$', cur['screen']):
                    seen.add(key(cur))
                    cur.pop('nt', None)
                    out.append(cur)
                cur = None
                m = re.match(r'^###\s+(?P<id>\S+)\s+[—-]\s+(?P<screen>.+)$', line)
                if m:
                    cur = {'id': m['id'], 'screen': m['screen'].strip(), 'saw': ''}
                else:
                    sect = line
            elif cur:
                m = re.match(r'(?i)^\*\*Saw:\*\*\s*(?P<s>.+)$', line)
                if m:
                    s = re.split(r'(?i)\| Independent re-test', m['s'])[0].strip()
                    cur['nt'] = bool(re.search(r'(?i)\(cause: env-data\)', s))
                    cur['saw'] = s[:497] + '...' if len(s) > 500 else s
    return out
