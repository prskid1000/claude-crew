"""pokey retest: create a RETEST QA item for a live fix (same -Code replaces it).
Usage: verb `retest` (pokey.py VERBS). Exit codes: 0 ok · 1 crash · 2 usage.
Sections: L12-96 retest"""
import contextlib, json, os, os.path as osp, re, shutil, sys

from _kit.cli import aliases
from _kit.config import split_list
from _kit.jsonio import read_json, write_atomic
from _kit.paths import kit_stamp


# ---- retest: RETEST item for a live fix
@aliases(task=['Item'], mrs=['Mr'])
def retest(*, run_dir, task, code, title='', mrs='', only: list = None, lane=''):
    """Create or replace a RETEST item for a live fix using task text/comments and -Only (or latest ### ids)."""
    from _kit import tracker
    from pokey.lib.common import kind_prefix
    from pokey.lib.prepare import add_guide_map
    from pokey.lib.targets import qa_lanes, resolve_qa_lane
    lanes = qa_lanes()
    if not lane and not lanes:
        raise RuntimeError('retest: no QA lane: set qa.lanes (kit.local.json) or pass -Lane; nothing written')
    lane = mem_name(resolve_qa_lane(lane)) if lane else list(lanes)[0]
    only = split_list(only or [])
    t = tracker.get_task(task) or {}
    if not t.get('name'):
        raise RuntimeError(f'cannot read task {task} (tracker {tracker.TYPE or "?"}: CLI auth / config?)')
    try:
        cm = tracker.get_comments(task) or []
    except Exception as e:
        if not only:   # without them the failed checks to run again are unknown
            raise RuntimeError(f'retest: the comments of {task} cannot be read ({e}): run it again, or pass -Only') from e
        print(f'retest: WARN the comments of {task} were not read: {e}', file=sys.stderr)
        cm = []
    out = []
    if not only:   # rerun ids: ### headings
        for txt in [str(t.get('description') or '')] + [str(x.get('text') or '') for x in sorted(cm, key=lambda x: str(x.get('date') or ''), reverse=True)]:
            ids = list(dict.fromkeys(re.findall(r'(?m)^###\s+(\S+)\s+[—-]\s+', txt)))
            if ids:
                only = ids
                break
    if not title:
        title = 'RETEST ' + re.sub(rf'^{re.escape(kind_prefix("bug"))}\s*', '', str(t['name']))
    md = (f"# {t['name']}\n\nTask: {t.get('url') or ''}  Status: {t.get('status') or ''}\n\n"
          f"RETEST of the fix: run the failed checks ({', '.join(only)}) again on the deployed build, same steps and data where possible. "
          f"Check the fix is deployed first (pokey.py deployed -Mrs {mrs}); not deployed = NOT_TESTED.\n\n## Description\n\n{t.get('description') or ''}\n\n"
          '## Comments (oldest first)\n')
    for x in cm:
        md += f"\n---\n**{x.get('user') or ''}** {x.get('date') or ''}\n\n{x.get('text') or ''}\n"
    os.makedirs(f'{run_dir}/tasks', exist_ok=True)
    gf = f'{run_dir}/tasks/{task}.md'
    with open(gf, 'w', encoding='utf-8-sig') as h:
        h.write(md + '\n')
    add_guide_map(gf)
    out += archive_round(run_dir, code)   # reused code
    r = read_json(f'{run_dir}/run.json')
    if not isinstance(r, dict):
        raise RuntimeError(f'retest: no readable run.json in {run_dir}')
    tgt = next((i['target'] for i in r.get('items') or [] if i.get('target') and any(s.get('id') == task for s in i.get('subtasks') or [])), None)   # a deploy target, never the job's group
    r['items'] = [i for i in (r.get('items') or []) if i.get('code') != code] + [
        {'code': code, 'lane': lane, 'title': title, 'guideFile': gf, 'retest': True, 'added': kit_stamp(), 'only': only, **({'target': tgt} if tgt else {}),
         'subtasks': [{'id': task, 'name': t['name'], 'mrs': mrs, 'status': t.get('status') or ''}]}]
    write_atomic(f'{run_dir}/run.json', json.dumps(r, indent=2, ensure_ascii=False))
    rd = run_dir.replace('\\', '\\\\')
    out.append(f"added {code} (retest of {task}, checks {', '.join(only)}) to {run_dir}/run.json - launch: Workflow testy {{ runDir: '{rd}', only: ['{code}'], instance: 'w<next>' }}")
    return out


def archive_round(run_dir, code):
    """Move an item's earlier round (finalize.json, held.json, results.json, results-retry.json) and its pictures (shots/, evidence/,
    evidence-renames.json) into <code>/round[-<n>]/ so the code tests afresh; -> its line."""
    from pokey.lib.common import naming_next
    old = [p for p in (osp.join(f'{run_dir}/{code}', n) for n in ('finalize.json', 'held.json', 'results.json', 'results-retry.json')) if osp.exists(p)]
    if not old:
        return []
    arc = osp.join(f'{run_dir}/{code}', naming_next('round', '', f'{run_dir}/{code}'))
    os.makedirs(arc, exist_ok=True)
    run = read_json(f'{run_dir}/run.json')
    item = next((i for i in (run.get('items') if isinstance(run, dict) else None) or [] if isinstance(i, dict) and i.get('code') == code), None)
    if item:   # what this round was (a first item or a retest): finalize_publish first_round_ids
        write_atomic(osp.join(arc, 'item.json'), json.dumps(item, indent=2, ensure_ascii=False))
    pics = [p for n in ('shots', 'evidence', 'evidence-renames.json') if osp.exists(p := osp.join(f'{run_dir}/{code}', n))]   # no proof of the new build
    for f in pics:   # first: a locked picture stops it while the round's files are still there, the next try archives again
        with contextlib.suppress(FileNotFoundError):
            os.replace(f, osp.join(arc, osp.basename(f)))
    for f in old:
        if osp.exists(f):   # another worker's results saved may have moved it first
            try:
                shutil.move(f, arc)
            except FileNotFoundError:
                pass
    return [f"archived the earlier round of {code} ({', '.join(osp.basename(f) for f in old + pics)}) to {arc}"]


def mem_name(lane):
    return lane.get('name') if isinstance(lane, dict) else getattr(lane, 'name', lane)
