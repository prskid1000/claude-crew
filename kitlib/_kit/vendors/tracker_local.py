"""tracker-local (_kit/vendors/tracker_local.py): the built-in trackers 'command' (tracker.commands CLI lines) and 'none'
(a local store .state/tracker-none + log); always loaded by tracker.init. Mine-only selection: _kit/tracker.py (me, select_mine).
Usage: imported by _kit.tracker (registers itself). Exit codes: none (library).

Sections: L19-21 _commands · L24-26 _cmd_caps · L29-37 _cmd · L43-44 _url · L47-52 _view · L55-57 _set · L60-73 _create ·
  L76-81 _edit_comment · L84-86 _labels · L89-95 _move · L98-100 _list"""
import json, os, re
import os.path as osp

from .. import adapters
from .. import tracker as T
from ..config import setting
from ..paths import kit_path

_CMD_CAPS = (('checklist', 'checklist'), ('statuses', 'statuses'), ('commentEdit', 'comment-edit'), ('commentDelete', 'comment-delete'),
             ('move', 'move'), ('attach', 'attach'), ('labels', 'labels'))


def _commands():
    c = setting('tracker.commands', None)
    return c if isinstance(c, dict) else {}


def _cmd_caps():
    c = _commands()
    return {k: bool(c.get(v)) for k, v in _CMD_CAPS}


def _cmd(a, v):
    from ..net import run_command
    c = _commands()
    if v in ('url', 'owner') and not c.get(v):
        return a.get('id') if v == 'url' else a.get('name')
    if T.DRY:
        print(f"DRYRUN: tracker command {v} {T.tr_short(json.dumps(a, separators=(',', ':'), default=str))}")
        return None
    return run_command('tracker', c, v, a)


adapters.register('tracker', 'command', {'caps': _cmd_caps, '*': _cmd})


def _url(a, v=''):
    return osp.join(kit_path('tracker-none'), re.sub(r'[^\w.-]', '_', str(a['id'])) + '.json')


def _view(a, v=''):
    o = T.tr_none(a['id'], 'view')
    if not o:
        return None
    subs = [T.tr_tags(T.tr_sub(x['id'], x.get('name'), x.get('status'), T.url(x['id'])), x.get('tags') or []) for x in T.tr_none_all() if x.get('parent') == a['id']]
    return T.tr_tags(T.tr_task(o['id'], o.get('name'), o.get('status'), T.url(o['id']), o.get('parent'), list(o.get('assignees') or []), o.get('list'), subs, o.get('description')), o.get('tags') or [])


def _set(i, what, fn, say):
    T.tr_none(i, what, fn)
    return say


def _create(a, v=''):
    from ..locks import locked
    d = kit_path('tracker-none', create=True)
    os.makedirs(d, exist_ok=True)

    def ch(o):
        o.update(name=a.get('name'), status=(T.statuses().get('open') or [None])[0], parent=a.get('parent'), list=a.get('list'),
                 assignees=[x for x in [a.get('assignee')] if x], description=a.get('description'))
    with locked(osp.join(d, 'LOCAL-next')):   # two creates at once never share a LOCAL-<n>
        n = 1 + len([x for x in os.listdir(d) if re.match(r'(?i)^LOCAL-.*\.json$', x)])
        while osp.exists(osp.join(d, f'LOCAL-{n}.json')):
            n += 1
        T.tr_none(f'LOCAL-{n}', f"create {a.get('name')}", ch)
    return {'id': f'LOCAL-{n}', 'url': T.url(f'LOCAL-{n}')}


def _edit_comment(o, a):
    hit = [c for c in o.get('comments') or [] if c.get('id') == a['comment']]
    if not hit:
        raise RuntimeError(f"tracker (none) comment-edit: no comment {a['comment']} on {a['id']}")   # the caller writes a new one
    for c in hit:
        c['text'] = a['text']


def _labels(o, a):
    rm = list(a.get('remove') or [])
    o['tags'] = list(dict.fromkeys(t for t in list(o.get('tags') or []) + list(a.get('add') or []) if t and t not in rm))


def _move(o, a):
    if a.get('top'):
        o['parent'] = None
    elif a.get('parent'):
        o['parent'] = a['parent']
    if a.get('list'):
        o['list'] = a['list']


def _list(a, v=''):
    return [T.tr_row(x['id'], x.get('name'), x.get('status'), [T.tr_who(w, w) for w in x.get('assignees') or []]) for x in T.tr_none_all()
            if (not a.get('list') or str(x.get('list') or '') == a['list']) and (T.status_is(str(x.get('status') or ''), a.get('logical')) or str(x.get('status') or '').lower() == str(a.get('status') or '').lower())]


adapters.register('tracker', 'none', {
    'url': _url,
    'view': _view,
    'status': lambda a, v='': _set(a['id'], f"status {a.get('status')}", lambda o: o.__setitem__('status', a.get('status')), f"status of {a['id']}: {a.get('status')} (tracker none)"),
    'comment': lambda a, v='': _set(a['id'], f"comment {a.get('text')}", lambda o: T.tr_none_note(o, a.get('text')), f"commented on {a['id']} (tracker none)"),
    'comments': lambda a, v='': list((T.tr_none(a['id'], 'comments') or {}).get('comments') or []),
    'comment-edit': lambda a, v='': _set(a['id'], f"comment-edit {a.get('comment')}", lambda o: _edit_comment(o, a), f"edited comment {a.get('comment')} on {a['id']} (tracker none)"),
    'comment-delete': lambda a, v='': _set(a['id'], f"comment-delete {a.get('comment')}", lambda o: o.__setitem__('comments', [c for c in o.get('comments') or [] if c.get('id') != a['comment']]), f"deleted comment {a.get('comment')} on {a['id']} (tracker none)"),
    'create': _create,
    'describe': lambda a, v='': _set(a['id'], 'describe', lambda o: o.__setitem__('description', a.get('text')), f"described {a['id']} (tracker none)"),
    'rename': lambda a, v='': _set(a['id'], f"rename {a.get('name')}", lambda o: o.__setitem__('name', a.get('name')), f"renamed {a['id']} (tracker none)"),
    'assign': lambda a, v='': _set(a['id'], f"assign {a.get('assignee')}", lambda o: o.__setitem__('assignees', [a.get('assignee')]), f"assigned {a['id']} to {a.get('assignee')} (tracker none)"),
    'labels': lambda a, v='': _set(a['id'], f"labels +{','.join(a.get('add') or [])} -{','.join(a.get('remove') or [])}", lambda o: _labels(o, a), f"tags of {a['id']} (tracker none)"),
    'move': lambda a, v='': _set(a['id'], f"move {a.get('parent') or ''}{a.get('list') or ''}", lambda o: _move(o, a), f"moved {a['id']} (tracker none)"),
    'attach': lambda a, v='': _set(a['id'], f"attach {a.get('file')}", lambda o: T.tr_none_note(o, f"{a.get('text') or ''} [attachment: {a.get('file')}]"), f"attached {a.get('leaf')} to {a['id']} (tracker none)"),
    'list': _list,
    'owner': lambda a, v='': a.get('name'),
    'statuses': lambda a, v='': None,
})
