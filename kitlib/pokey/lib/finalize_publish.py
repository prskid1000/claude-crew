"""pokey finalize publish: evidence upload, report, tracker per subtask, indexes (moved from finalize.py; finalize re-exports _publish).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L16-759 publish"""
import contextlib, datetime as dt, getpass, glob, json, os, os.path as osp, re, sys

from _kit import os_, paths
from _kit.clock import parse as when   # an ISO stamp (naive = local) -> aware datetime | None
from _kit.steps import step_on
from _kit.jsonio import dumps, read_json, write_atomic
from pokey.lib.common import say
from pokey.lib.finalize import (L, deployed_before, eq, file_findings, is_unproven, new_defect, own_scope, py_run, results_hash, take_lock,
                                tool, warn)
from pokey.lib.report import EVIDENCE_EXT, nt_question, nt_reasons, ps as s, report_html, report_md


# ---- publish: 1 evidence upload, 2 report, 3 tracker per subtask (result rule, SKILL.md step 5), 4 indexes
def _publish(x, files, v_changed, tr, no_tracker, force):
    p = _Publish(x, tr, no_tracker, force)
    p.upload_evidence(files, v_changed)
    p.write_report()
    return p.post_results()


def _cnt(arr, k):
    return len([c for c in arr if eq(c.get('result'), k)])


def _known_bug(c):
    return bool(s(c.get('knownBug')).strip())


class _Publish:
    """One item's publish: the run item, its evidence map, report url and tracker settings, shared by the steps below."""

    def __init__(self, x, tr, no_tracker, force):
        from _kit.config import conf
        self.x, self.tr, self.no_tracker, self.force = x, tr, no_tracker, force
        self.d, self.code, self.item, self.res, self.run, self.run_dir, self.rtype, self.title, self.date = (
            x[k] for k in ('d', 'code', 'item', 'res', 'run', 'run_dir', 'rtype', 'title', 'date'))
        self.leaf, self.run_key, self.tt = osp.basename(self.run_dir), x['run_key'], conf().tracker_type
        self.report_key = x['run_key'] if x.get('doc_sib') else x['pub_key']   # another item on the task: a document each
        self.fin = f'{self.d}/finalize.json'
        prev = read_json(self.fin) if osp.exists(self.fin) and not force else None
        prev = prev if isinstance(prev, dict) else {}
        if not no_tracker and s(prev.get('resultsHash')) not in ('', results_hash(self.res.get('checks'))):   # corrected results: comment, report and status again, as -Force
            say(f'{self.code}: the results changed since the last publish: published again in full')
            self.force, prev = True, {}
        self.prev = prev
        self.tester = s(self.run.get('tester')) or getpass.getuser()
        self.target = s(self.item.get('target') or self.run.get('target'))

    def try_say(self, fn, what):
        try:
            return fn()
        except Exception as e:
            warn(f'tracker ({self.tt}): {what} failed: {e}')
            return None

    # ---- 1. evidence: report type host (gdocs: Drive) or the run folder; folder per run item, never the task's dev-loop folder
    def upload_evidence(self, files, v_changed):
        from _kit.os_ import new_temp_file
        prev, rtype = self.prev, self.rtype
        map_ = {'folderId': prev.get('folderId'), 'folderLink': prev.get('folderLink'), 'files': {}, 'local': False, 'label': None}
        if prev.get('folderId'):
            map_['files'] = {k: v for k, v in (prev.get('files') or {}).items() if k not in v_changed}
        ea = ['evidence', f'{self.title} {self.code} - test evidence ({self.date})', '--type', rtype, '--key', f'{self.run_key}:evidence']
        ea += ['--parent', s(self.run['driveParent'])] if self.run.get('driveParent') else []
        ea += ['--folder', s(prev['folderId'])] if prev.get('folderId') else []
        lf = new_temp_file('.txt')   # 80+ long paths broke the command-line limit
        with open(lf, 'w', encoding='utf-8') as h:
            h.write(''.join(f['path'] + '\n' for f in files if not map_['files'].get(f['name'])))
        try:
            ev_rc, ev, ev_err = py_run(tool('devtools'), *ea, '--files-from', lf)
        finally:
            with contextlib.suppress(OSError):
                os.remove(lf)
        for ln in ev_err:
            print(ln, file=sys.stderr)
        if ev_rc:
            raise RuntimeError(f"evidence upload ({rtype}) failed (exit {ev_rc}): {' | '.join((ev_err + ev)[-4:])} - nothing was published")
        try:
            evj = json.loads('\n'.join(ev))
        except ValueError:
            evj = None
        evj = evj if isinstance(evj, dict) else {}
        if evj.get('folderId'):
            map_.update(folderId=evj['folderId'], label=evj.get('label'))
            if evj.get('folderLink'):
                map_['folderLink'] = evj['folderLink']
            map_['files'].update(evj.get('files') or {})
        else:
            map_ = {'folderId': None, 'folderLink': self.d, 'files': {f['name']: {'id': None, 'link': f"{f['dir']}/{f['name']}", 'path': f['path']} for f in files},
                    'local': True, 'label': 'Run folder'}
        self.map = map_

    # ---- 2. report: report.html + report.md in the run folder, then published (or the posted one kept)
    def write_report(self):
        d, code, item, rtype = self.d, self.code, self.item, self.rtype
        self.checks = checks = L(self.res.get('checks'))
        self.guide_url = (item.get('guideUrl') or (f"https://docs.google.com/document/d/{item['guideId']}/edit" if item.get('guideId') and rtype == 'gdocs' else None)
                          or item.get('guideFile') or None)
        missing = [f"{s(c.get('id'))}: {s(e)}" for c in checks for e in L(c.get('evidence')) if e and not self.map['files'].get(s(e)) and re.match(EVIDENCE_EXT, osp.splitext(s(e))[1], re.I)]
        if missing:
            raise RuntimeError(f"{code}: {len(missing)} evidence file(s) cited but not uploaded - nothing was published: {'; '.join(missing)}. Check the upload output above, then re-run.")
        a = (self.title, code, item, self.res, self.map, self.run, self.tester, self.date, self.guide_url)
        with open(f'{d}/report.html', 'w', encoding='utf-8', newline='') as h:
            h.write(s(report_html(*a)) + '\n')
        cells = {}
        md = report_md(*a, cells=cells, d=d)
        with open(f'{d}/report.md', 'w', encoding='utf-8', newline='') as h:
            h.write(md + '\n')
        self.doc_url = doc_url = self.report_url(cells)
        self.report_file = None if not doc_url or re.match(r'^https?://', doc_url, re.I) else doc_url   # a kept file is attached to the task

    def report_url(self, cells):
        d, rtype, pd = self.d, self.rtype, s(self.prev.get('doc'))
        if re.match(r'^https?://', pd, re.I) and '/d//' not in pd and s(self.prev.get('report')) in ('', rtype):
            return pd   # a re-run keeps the posted report
        if not step_on('steps.test.report'):   # off on every route (testy, a direct finalize): report.md stays in the run folder, nothing published
            return ''
        newer = [self.newer_run(t.get('id')) for t in L(self.item.get('subtasks'))]
        if newer and all(newer):   # post_subtask says so
            if self.no_tracker:   # it returns before that
                warn(f'{self.run_key}: run {newer[0]} tested it later on {self.target}: no report published, it is only in {d}/report.md')
            return pd or (s((read_json(self.fin) or {}).get('doc')) if osp.isfile(self.fin) else '')   # '' on a first publish; a re-run keeps its report, -Force too
        if self.x['h_doc']:   # human testing doc: per-row results + '<env> run'; else the report by key
            with open(f'{d}/cells.json', 'w', encoding='utf-8') as h:
                json.dump(cells, h, indent=2, ensure_ascii=False)
            pa = [f'{d}/report.md', '--key', f"{self.x['pub_key']}:testing-doc", '--run', f'{d}/cells.json', '--run-id', self.run_key]
        else:
            pa = [f"{d}/report.{'html' if rtype == 'gdocs' else 'md'}", '--key', f'{self.report_key}:qa-report']
        rc, o, oe = py_run(tool('devtools'), 'doc', f'{self.title} {self.code} - Test Results ({self.date})', pa[0], self.map['folderId'] or d, '--type', rtype, *pa[1:], '--label', self.target)
        ot = ' '.join(o + oe)
        if not rc and o and not o[-1].startswith('devtools.py doc:'):   # the not-published notice is no report
            return o[-1].strip()
        if m := re.search(r'(\S+) was uploaded but not shared', ot):
            warn(ot)
            return m.group(1)
        if re.match(r'^https?://', pd, re.I):
            warn(f'report publish ({rtype}) failed - keeping the previous report {pd}: {ot}')
            return pd
        raise RuntimeError(f'report publish ({rtype}) failed and there is no previous report (nothing was posted to the tracker): {ot}')

    # ---- subtask rules: evidence links, finding text, siblings, new defects, failed testing, late merges, the outcome
    def evidence(self, c):
        return ', '.join(f"[{s(e)}]({self.map['files'][s(e)].get('link')})" if isinstance(self.map['files'].get(s(e)), dict) else s(e) for e in L(c.get('evidence')) if e)

    def format_check(self, c, hid=''):   # bossy.py bugbrief parses '### <id> — <screen>' + '**Saw:**'; hid: the QA<n> item it became
        cause = f" (cause: {s(c.get('cause'))})" if c.get('cause') else ''
        src = f"check {self.code} {s(c.get('id'))}: " if hid else ''
        return (f"### {hid or s(c.get('id'))} — {s(c.get('screen'))}{' (flaky)' if c.get('flaky') else ''}\n**Steps:** {src}{s(c.get('what_was_done'))}\n\n**Saw:** {s(c.get('observed'))}{cause}\n\n"
                f"**Independent re-test:** {s(c.get('verify')) if c.get('verify') else 'not re-tested'}\n\n**Evidence:** {self.evidence(c) or 'none'}\n")

    def tested_at(self):
        """When this item was tested: its results.json's time, as ISO text ('' without one)."""
        rp = osp.join(self.d, self.x.get('results') or 'results.json')
        return dt.datetime.fromtimestamp(osp.getmtime(rp)).astimezone().isoformat() if osp.isfile(rp) else ''

    def newer_run(self, tid):
        """'<run> (<day>)' of the newest posted run that tested this task on this target after this item was tested, else ''."""
        from _kit.jsonio import read_state
        mine = when(self.tested_at())
        rows = [(t, s(e.get('run'))) for e in L((read_state(paths.task_file(s(tid))) or {}).get('envRuns')) if e and s(e.get('run')) != self.leaf and eq(e.get('env'), self.target)
                and not e.get('noTracker') and not e.get('commentFailed') and (any(int(e.get(k) or 0) for k in ('pass', 'fail', 'newDefects', 'known', 'unproven')) or e.get('bug')) and (t := when(e.get('tested')))]
        t, run = max(rows, default=(None, ''))
        return f'{run} ({t:%Y-%m-%d %H:%M})' if t and mine and t > mine else ''

    def sib_record(self, code, tid):
        """(finalize.json of another item of this run, its posted record of the task or None: none yet, cut off before it, its comment refused, or -NoTracker)."""
        fr = read_json(f'{self.run_dir}/{code}/finalize.json')
        fr = fr if isinstance(fr, dict) else {}
        return fr, next((t for t in L(fr.get('subtasks')) if eq(t.get('id'), tid) and not t.get('noTracker') and not t.get('commentFailed')), None)

    def ran_ids(self, tid=None):
        """The check ids (lower case) this item's results have a row for; tid: on this task only."""
        return {s(c.get('id')).lower() for c in self.own_rows(tid)}

    def own_rows(self, tid=None):
        """This item's result rows; tid: only this task's, as subtask_counts picks them (one task: every row; a dup: its primary's)."""
        rows, dups = L(self.res.get('checks')), self.item.get('dups')
        if tid is None or len(L(self.item.get('subtasks'))) <= 1:
            return rows
        dup_of = next((v for k, v in dups.items() if eq(k, tid)), None) if isinstance(dups, dict) else None
        return [c for c in rows if eq(c.get('subtask_id'), tid)] or [c for c in rows if dup_of and eq(c.get('subtask_id'), dup_of)]

    def not_rerun(self):
        """The checks a retest was asked to run again (only) and has no row for."""
        return [s(v) for v in L(self.item.get('only')) if v and s(v).lower() not in self.ran_ids()] if self.item.get('retest') else []

    def left_pending(self, code, ids, tid):
        """The PENDING ids of item code that its follow-up item (testy: <code><lane initial>, only: [ids]) has no result for yet."""
        done = set()
        for i in L(self.run.get('items')):
            c = s(i.get('code'))
            if len(c) == len(code) + 1 and c.startswith(code) and i.get('only'):
                own = c == self.code
                r = {} if own else self.sib_record(c, tid)[1] or {}
                done |= {s(v.get('id')).lower() for v in self.own_rows(tid) if not eq(v.get('result'), 'PENDING')} if own else {s(v).lower() for v in L(r.get('ranIds'))}
        return [v for v in ids if s(v).lower() not in done]

    def tested_ts(self, code):
        f = osp.join(self.d, self.x.get('results') or 'results.json') if code == self.code else f'{self.run_dir}/{code}/results.json'
        return osp.getmtime(f) if osp.isfile(f) else 0

    def rows_run(self, code, tid):
        """The check ids (lower case) item code has a result for on this task (tid None, own code: on any); PENDING is none."""
        if code == self.code:
            return {s(c.get('id')).lower() for c in self.own_rows(tid) if not eq(c.get('result'), 'PENDING')}
        return {s(v).lower() for v in L((self.sib_record(code, tid)[1] or {}).get('ranIds'))}

    @staticmethod
    def not_passed(rows):
        """The check ids (lower case) of the FAIL and NOT_TESTED rows; a row without a result counts too."""
        return {s(c.get('id')).lower() for c in rows if s(c.get('result')).upper() in ('', 'FAIL', 'NOT_TESTED')}

    def first_open(self, code, tid):
        """The check ids first item code did not pass on this task, answered since or not (a record from before openIds: all it ran)."""
        if code == self.code:
            return self.not_passed(self.own_rows(tid))
        r = self.sib_record(code, tid)[1] or {}
        return {s(v).lower() for v in L(r.get('openIds', r.get('ranIds')))}

    def first_round_ids(self, code, later, tid):
        """The check ids (lower case) of item code's archived rounds as a first item on task tid that did not pass (as first_open); no readable rows: its posted openIds or ranIds, else all of later."""
        out = set()
        for d in glob.glob(f'{glob.escape(self.run_dir)}/{glob.escape(code)}/round*/'):
            item = read_json(osp.join(d, 'item.json'))   # retest.archive_round
            if isinstance(item, dict) and (item.get('retest') or item.get('only')) or not any(osp.exists(osp.join(d, n)) for n in ('results.json', 'finalize.json')):
                continue   # a retest's or follow-up's own earlier round, or pictures only (an archive cut short)
            ts = [s(v.get('id')) for v in L(item.get('subtasks')) if isinstance(v, dict)] if isinstance(item, dict) else []
            if ts and not any(eq(v, tid) for v in ts):
                continue   # it tested another task: its ids are not this task's
            res = read_json(osp.join(d, 'results.json'))
            rows = res.get('checks') if isinstance(res, dict) else None
            if not isinstance(rows, list) or not all(isinstance(v, dict) for v in rows):
                fin = read_json(osp.join(d, 'finalize.json'))
                rec = next((v for v in L(fin.get('subtasks') if isinstance(fin, dict) else None) if isinstance(v, dict) and eq(v.get('id'), tid)), {})
                ids = rec.get('openIds', rec.get('ranIds'))
                if not isinstance(ids, list):
                    return set(later)
                rows = [{'id': v} for v in ids]
            mine = [v for v in rows if eq(v.get('subtask_id'), tid)] if len(ts) > 1 else []
            out |= self.not_passed(mine or rows)
        return out

    def ran_after(self, code, tid):
        """The ids of item code that a retest tested later answers; an id two first items did not pass names neither: it stays."""
        items, t = L(self.run.get('items')), self.tested_ts(code)
        later = set().union(*(self.rows_run(c, tid) for i in items if t and i.get('retest') and (c := s(i.get('code'))) != code and self.tested_ts(c) > t))
        first = [v for i in items if later and not i.get('retest') and not i.get('only') for v in self.first_open(s(i.get('code')), tid)]
        for c in [s(i.get('code')) for i in items if later and i.get('retest')]:   # a retest on a first item's own code: its archived round had these ids
            first += self.first_round_ids(c, later, tid)
        return {v for v in later if first.count(v) < 2}

    def ran_later(self, c, tid):
        """A row another item of this run answered: a PENDING its follow-up ran, a FAIL or NOT_TESTED a later retest ran again."""
        i = s(c.get('id'))
        if eq(c.get('result'), 'PENDING'):
            return not self.left_pending(self.code, [i], tid)
        return s(c.get('result')).upper() in ('FAIL', 'NOT_TESTED') and i.lower() in self.ran_after(self.code, tid)

    def still_open(self, r, code, tid):
        """A sibling's record without the FAIL and NOT_TESTED rows a later retest answered."""
        gone = self.ran_after(code, tid)
        cut = {k: [v for v in L(r.get(k)) if s(v).partition(' -> ')[0].lower() not in gone] for k in ('failIds', 'newIds', 'known', 'unproven') if r.get(k)}
        out = {**r, **cut, **({'fail': len(cut['failIds'])} if 'failIds' in cut else {})}
        if r.get('newIds') and not cut['newIds']:
            out['bugError'] = None
        nt = [v for v in L(r.get('ntRows')) if s(v.get('id')).lower() not in gone]
        if r.get('ntRows') and len(nt) < len(r['ntRows']):
            out.update(notTested=len(nt), notTestedHold=len([v for v in nt if s(v.get('cause')) in self.nt_hold]), ntWhy=nt_reasons(nt))
        out['total'] = int(r.get('total') or 0) - sum(len(L(r.get(k))) - len(v) for k, v in cut.items()) - (len(L(r.get('ntRows'))) - len(nt))
        return out

    def sibling_hold(self, tid):   # last item on a shared task decides; a retest supersedes the FAILs its only list names (K68r)
        item, run, code = self.item, self.run, self.code
        h = {'pass': 0, 'fail': 0, 'notTested': 0, 'notTestedHold': 0, 'bugError': None, 'pending': 0, 'ntWhy': [], 'unproven': [],
             'shown': [], 'shownPass': 0, 'shownTotal': 0, 'red': False, 'fails': [], 'known': [], 'defects': [], 'kept': False, 'bugs': [], 'findings': [], 'docs': [], 'outOfScope': 0, 'notRerun': []}   # shown ...: for the comment
        only, ran = [s(v) for v in L(item.get('only')) if v], self.ran_ids(tid)
        redone, asked = dict.fromkeys(self.rows_run(code, None), self.tested_ts(code)), [(v, self.tested_ts(code)) for v in self.not_rerun()]
        again = [v for v in only if v.lower() in ran]   # asked again and run: an earlier FAIL this retest has no row for stands
        for c in [s(i.get('code')) for i in L(run.get('items')) if s(i.get('code')) != code]:
            fr, r = self.sib_record(c, tid)
            if not r or r.get('newerRun'):   # a newer run's result stands for it
                continue
            r, ts = self.still_open(r, c, tid), self.tested_ts(c)
            for v in self.rows_run(c, tid):
                redone[v] = max(ts, redone.get(v, 0))
            asked += [(s(v), ts) for v in L(r.get('notRerun'))]   # open until an item tested later runs it
            other = any(i.get('retest') for i in L(run.get('items')) if s(i.get('code')) == c)
            sup = bool(item.get('retest')) and not other
            h['fail'] += int(r.get('fail') or 0) if not sup else len([f for f in L(r.get('failIds')) if s(f) not in again]) if r.get('failIds') is not None and only else 0
            h['pass'] += int(r.get('pass') or 0)   # a retest repeats the FAILs only: the round it retests keeps its passes
            fails = [s(f) for f in L(r.get('failIds')) if not sup or only and s(f) not in again] or ([f"{r.get('fail')} check(s)"] if int(r.get('fail') or 0) and not sup and r.get('failIds') is None else [])
            if fails or not sup:
                h['shown'].append(c)
                h['fails'] += [f'{c}/{f}' for f in fails]
                h['docs'] += [f'{c}: {doc}'] if re.match(r'^https?://', doc := s(fr.get('doc')), re.I) and doc != self.doc_url else []
            if sup:
                h['shownTotal'] += len(fails)
                h['red'] = h['red'] or bool(fails)
                continue
            if L(r.get('pendingIds')):
                left = self.left_pending(c, L(r['pendingIds']), tid)
                r = {**r, 'pending': len(left), 'total': int(r.get('total') or 0) - len(r['pendingIds']) + len(left)}
            new = [f'{c}/{s(i)}' for i in L(r.get('newIds'))]
            h['shownPass'] += int(r.get('pass') or 0)
            h['shownTotal'] += int(r.get('total') or 0) - int(r.get('outOfScope') or 0)
            h['outOfScope'] += int(r.get('outOfScope') or 0)
            h['red'] = h['red'] or bool(fails or new or L(r.get('known')) or L(r.get('unproven')))
            h['known'] += [f"{c}/{i} ({b})" for i, _, b in (s(k).partition(' -> ') for k in L(r.get('known')))]
            h['findings'] += [s(i) for i in L(r.get('findings'))]
            h['bugs'] += [s(r['bug'])] if r.get('bug') else []
            h['defects'] += new if not r.get('findings') and not r.get('bugError') else [c] if r.get('bug') else []
            h['kept'] = h['kept'] or bool(new and not (r.get('findings') or r.get('bug') or r.get('bugError')))
            for k in ('notTested', 'notTestedHold', 'pending'):
                h[k] += int(r.get(k) or 0)
            old = [f"{r.get('notTested')} check(s), blocker not recorded: finalize -Code {c} again"] if int(r.get('notTested') or 0) else []   # a finalize.json from before ntWhy
            h['ntWhy'] += [f'{c}/{s(w)}' for w in L(r.get('ntWhy')) or old]
            h['unproven'] += [f'{c}/{s(u)}' for u in L(r.get('unproven'))]
            if r.get('bugError'):
                h['bugError'] = f"{c}: {r['bugError']}"
        h['notRerun'] = [v for v, ts in asked if v.lower() not in redone or redone[v.lower()] <= ts]
        for f in glob.glob(f'{glob.escape(self.d)}/round*/finalize.json') if item.get('retest') else []:   # a retest on the same code: its own earlier rounds
            h['pass'] += sum(int(t.get('pass') or 0) for t in L((read_json(f) or {}).get('subtasks')) if eq(t.get('id'), tid) and not t.get('noTracker'))
        return h

    def add_new_defects(self, st, defects):   # never a subtask (owner 2026-12-18): this feature -> QA<n> Items + one comment on the tested task; defect other -> one top-level [Bug] each
        from _kit.config import setting
        from _kit.markdown import md_link
        from pokey.lib.common import kind_prefix
        if s(setting('process.qaResult.newDefect', 'items')) == 'none':
            return {'none': True}
        rel = take_lock('kit-bugs-' + paths.hash_text(self.run_dir.lower())[:16], 'qa.bugsLockSec')
        if not rel:
            from _kit.params import param
            raise RuntimeError(f"bugs.json of {self.run_dir} is locked by another finalize for {param('qa.bugsLockSec')} s (qa.bugsLockSec): re-run finalize -Code {self.code}")
        try:
            f = f'{self.run_dir}/bugs.json'
            m = read_json(f) if osp.exists(f) else {}
            done = dict((m if isinstance(m, dict) else {}).get('findings') or {})   # '<task>|<code>|<check>' -> its QA<n> item or [Bug] id: a re-run adds nothing twice

            def save():   # after each tracker write: a later failure never files it twice
                with open(f, 'w', encoding='utf-8') as h:
                    h.write(dumps({'findings': done}) + '\n')
            return file_findings(st, defects, done, save, {'code': self.code, 'title': self.title, 'date': self.date, 'report': md_link(self.doc_url), 'fmt': self.format_check,
                                                           'evidence': self.evidence, 'list': self.bug_list, 'owner': s(self.tr.get('owner')), 'can_create': self.can_create,
                                                           'bug': kind_prefix('bug'), 'try': self.try_say})
        finally:
            rel()

    def set_failed_testing(self, rec, st):   # process.qaResult.fail: role (default) | reopen (inProgress) | none (status kept)
        from _kit import tracker
        from _kit.config import setting
        from _kit.markdown import format_doc
        try_say = self.try_say
        qf = s(setting('process.qaResult.fail', 'role'))
        if qf == 'none':
            rec['keptOpen'] = 'process.qaResult.fail none: status kept'
            return
        if held := self.moved(st):   # not read: a failure is still written
            rec['keptOpen'] = held
            return
        if qf == 'reopen':
            sr = try_say(lambda: s(tracker.set_status(st['id'], 'inProgress', 'failed testing')), f"set {st['id']} inProgress (process.qaResult.fail reopen)")
            if s(sr).startswith('SKIPPED'):
                rec['keptOpen'] = s(sr)[9:]
            elif sr is not None:
                rec.update(failedTesting=True, statusFallback='inProgress')
            else:
                rec['keptOpen'] = 'the tracker refused inProgress (see warning)'
            return
        sr = try_say(lambda: s(tracker.set_status(st['id'], 'failedTesting')), f"set {st['id']} failedTesting")
        skipped = lambda: s(sr).startswith('SKIPPED') and 'has no failedTesting status' not in s(sr)
        stuck = ''
        if skipped() and try_say(lambda: tracker.status_is(s((tracker.get_task(st['id']) or {}).get('status')), ['closed']), f"read the status of {st['id']}"):
            why = 'failed' if rec['fail'] else 'failed or was not tested'
            sr = try_say(lambda: s(tracker.set_status(st['id'], 'failedTesting', f'a check of {self.run_key} {why} after it was closed')), f"reopen {st['id']}")
            if sr is not None and not skipped():
                rec['reopened'] = True
                warn(f"{st['id']} was closed and a check {why}: reopened")
            else:
                stuck = f"{st['id']} is closed and a check {why}, but the tracker kept it closed: reopen it by hand"
        if skipped():
            if stuck:
                warn(stuck)
            rec['keptOpen'] = s(sr)[9:]   # not a role transition from where it is now
            return
        ok = True if sr is not None and 'has no failedTesting status' not in sr else None
        if ok:
            self.fail_kids(rec, st)
        else:
            fb = try_say(lambda: s(tracker.set_status(st['id'], 'inProgress', 'failed testing, no failedTesting status')), f"set {st['id']} inProgress (fallback: no failedTesting status)")
            ok = True if fb is not None and not fb.startswith('SKIPPED') else None
            if ok is not None:
                rec['statusFallback'] = 'inProgress'
                try_say(lambda: tracker.add_comment(st['id'], format_doc('status-comment', {'event': 'no-failed-status'})), f"comment on {st['id']}")
        if ok is not None:
            rec['failedTesting'] = True
        else:
            if stuck:
                warn(stuck)
            rec['keptOpen'] = 'the tracker refused the failedTesting status (see warning)'

    def moved(self, st):
        """Why the status stays: a person moved the task since the test. No move: the status it was tested in (st['status']), the kit's own
        last write since the test (task file kitStatus), a later step of the flow, closed (a later FAIL reopens it); on hold always stays; '' = not moved, None = status not read."""
        from _kit import tracker
        from _kit.jsonio import read_state

        def read():
            tracker.clear_memo(st['id'])
            t = tracker.get_task(st['id'])
            if not t:
                return None
            now, tested = s(t.get('status')), s(st.get('status'))
            if not now:
                return ''
            rec, since = read_state(paths.task_file(s(st['id']))) or {}, when(self.item.get('added') or self.run.get('started'))
            at = when(rec.get('kitStatusAt'))
            wrote = s(rec.get('kitStatus')) if at and since and at >= since else ''
            later = ['closed', *(['inTest'] if not tracker.status_is(tested, ['closed']) else []), *(['promoted'] if not tracker.status_is(tested, ['inTest', 'closed']) else [])]
            if not tracker.status_is(now, ['onHold']) and (now.lower() in (tested.lower(), wrote.lower()) or tracker.status_is(now, [*later, *([wrote] if wrote else [])])):
                return ''
            return f"moved to {now} since the test: status kept" if tested or tracker.status_is(now, ['onHold']) else f'its status at the test is not recorded (now {now}): status kept'
        return self.try_say(read, f"read the status of {st['id']}")

    def fail_kids(self, rec, st, again=False):
        """A parent and its subtasks follow one result (owner, 2026-11-19); not read or not set: rec.kidsLeft, the next finalize tries again."""
        from _kit import tracker

        def read():
            tracker.clear_memo(st['id'])
            t = tracker.get_task(st['id'])
            if not t:
                raise RuntimeError('no answer')
            return [] if again and not tracker.status_is(s(t.get('status')), ['failedTesting']) else L(t.get('subtasks'))   # the parent moved on
        kids, what = self.try_say(read, f"read the subtasks of {st['id']}"), 'its subtasks could not be read'
        left = kids is None
        for kid in kids or []:
            if kid.get('id') and tracker.status_is(s(kid.get('status')), ['promoted', 'inTest']):
                if self.try_say(lambda: tracker.set_status(kid['id'], 'failedTesting') or True, f"set subtask {kid['id']} failedTesting (its parent {st['id']} failed testing)") is None:
                    left, what = True, 'a subtask kept its status'
        rec.pop('kidsLeft', None)
        if left:
            rec['kidsLeft'] = True
            warn(f"{st['id']} failed testing but {what}: run finalize -Code {self.code} again")

    mr_unread = ()   # late_merges: MRs the host did not answer for

    def late_merges(self, st):   # the task's MRs merged after this item started and not deployed to its target before then
        from _kit import host
        from _kit.jsonio import read_tracking
        from pokey.lib.prepare import deploy_records
        self.mr_unread = []
        m = re.match(r'^(\d{4}-\d{2}-\d{2}-\d{6})', self.leaf)
        t0 = dt.datetime.strptime(m.group(1), '%Y-%m-%d-%H%M%S').astimezone() if m else when((read_json(f'{self.run_dir}/run.json') or {}).get('started'))
        i0 = when(self.item.get('added')) if self.item.get('added') else min((dt.datetime.fromtimestamp(osp.getmtime(osp.join(r, f))).astimezone()
                                                                            for sub in ('shots', 'evidence') for r, _, fs in os_.walk(f'{self.d}/{sub}') for f in fs), default=None)
        if i0 and (not t0 or i0 > t0):
            t0 = i0
        if not t0:
            return []
        trk = ((read_tracking().get('tasks') or {}).get(s(st['id'])) or {})
        refs = list(dict.fromkeys(v for v in re.split(r'[,\s]+', s(st.get('mrs'))) + [s(v) for v in L(trk.get('mrs'))] if re.match(r'^[\w./-]+!\d+$', v)))
        late, records = [], deploy_records()
        for ref in [r for r in refs if not deployed_before(r, self.target, t0, records)]:
            rp, iid = ref.split('!', 1)
            mr = None
            for _ in range(2):   # one lost answer never holds a good result
                with contextlib.suppress(Exception):
                    mr = mr or host.invoke('mr.get', {'repo': host.host_project(rp, raw=True), 'n': iid}, no_memo=True)
            if not isinstance(mr, dict) or not mr:   # not read is not "no newer fix"
                self.mr_unread.append(ref)
                continue
            ma = when(mr.get('merged_at')) if mr.get('merged_at') else None
            if ma and ma > t0:
                late.append(ref)
        return late

    def resolve_outcome(self, rec, st, pend):
        from _kit import tracker
        from pokey.lib.common import kit_cmd
        code, run, target, try_say = self.code, self.run, self.target, self.try_say
        others = [s(i.get('code')) for i in L(run.get('items')) if s(i.get('code')) != code and [t for t in L(i.get('subtasks')) if eq(t.get('id'), st['id'])]
                  and not self.sib_record(s(i.get('code')), st['id'])[1]]
        if others:
            rec['waitingFor'] = others
            return
        if rec.get('late'):   # owner, 2026-11-19
            rec['keptOpen'] = f"status unchanged: {', '.join(rec['late'])} merged after this run started (a newer fix round): retest after their deploy"
            return
        if pend and not rec['fail']:   # an own FAIL decides now
            rec['keptOpen'] = f'{pend} check(s) pending in another lane'
            return
        if not rec['total'] + rec['ranLater']:   # 0 of 0 is not a pass
            rec['keptOpen'] = 'no check carries this task id (subtask_id)'
            return
        sib = self.sibling_hold(st['id'])
        if sib['pending'] and not (rec['fail'] + sib['fail']):
            rec['keptOpen'] = f"{sib['pending']} check(s) of a sibling item pending in another lane"
            return
        if self.is_local and not (rec['fail'] + sib['fail']) and (rec['notTested'] + sib['notTested']):   # local env: untested = ENV-FIX
            rec['keptOpen'] = f"local env {self.is_local}: {rec['notTested'] + sib['notTested']} check(s) not tested ({'; '.join(rec['ntWhy'] + sib['ntWhy'])}): ENV-FIX + pokey.py retest"
            return
        if not (rec['fail'] + sib['fail'] + sib['notTested']) and rec['undeployed'] and rec['undeployed'] == rec['notTested']:   # every MR N/A here: another product
            from pokey.lib.prepare import deployed_rows, other_target
            st_mrs = [v for v in re.split(r'[,\s]+', s(st.get('mrs'))) if re.match(r'^[\w./-]+!\d+$', v)]
            dep = deployed_rows(st_mrs, target) if st_mrs else []
            if unread := [r for r in dep if r.get('state') == 'UNKNOWN']:   # not read is no result
                rec['keptOpen'] = f"deploy state of {unread[0].get('mr')} on {target} not read ({unread[0].get('detail')}): run finalize again"
                return
            if other_target(dep):
                rec['keptOpen'] = f"other product / target: {', '.join(st_mrs)} N/A on {target} (not undeployed): test it on its own target"
                return
        hold = int(rec['notTestedHold']) + int(sib['notTestedHold'])   # owner decides (close / retest)
        if rec['fail'] + sib['fail'] + rec['notTested'] + sib['notTested'] - hold:
            self.set_failed_testing(rec, st)
            return
        if hold:
            why = '; '.join(rec['ntWhy'] + sib['ntWhy'])   # each check's exact blocker, never only its cause class (owner 2026-12-07)
            rec['keptOpen'] = f'{hold} check(s) not tested, no developer can fix: {why}. Status kept, the owner decides'
            rec['decision'] = try_say(lambda: ' '.join(kit_cmd(
                'bossy', 'decide', 'ask', '-Run', self.leaf, '-Agent', f'qa-{code}', '-Item', st['id'], '-Task', st['id'],
                '-Question', nt_question(st['id'], hold, why, self.doc_url),
                '-Options', 'A: close it — testers see it done; the untested checks stay unproven', 'B: keep it open for a retest — it stays in test until the blockers above are fixed and a run covers those checks',
                '-Recommend', 'B', '-Context', f"the agent run could not test every check of {st['id']}; the rest passed")[1]), f"ask the owner about {st['id']}")
            return
        unp = [s(u) for u in L(rec.get('unproven'))] + sib['unproven']
        if unp:   # a standing FAIL is no pass: closing hid T4 X1 (testy-intest 2026-12-09)
            rec['keptOpen'] = f"unproven FAIL {', '.join(unp)} (verify inconclusive): watchy triage, then finalize -Force"
            return
        if self.orphans:   # never dropped
            rec['keptOpen'] = f"{len(self.orphans)} check(s) name no subtask of this item ({', '.join(dict.fromkeys(s(c.get('subtask_id')) or 'none' for c in self.orphans))}): fix their subtask_id, finalize again"
            return
        if rec.get('bugError') or sib['bugError']:   # never close while a defect is untracked
            rec['keptOpen'] = f"new defects have no Item or [Bug] task ({rec.get('bugError') or sib['bugError']})"
            return
        if rec.get('findings'):   # its own open work now: closes after the fix wave and a retest
            rec['keptOpen'] = f"QA findings {', '.join(rec['findings'])} are open Items on it: supervise ACT -> bugbrief fix wave, then a retest"
            return
        if self.mr_unread:
            rec['keptOpen'] = f"{', '.join(self.mr_unread)} could not be read: a fix merged after this test may be untested: run finalize again"
            return
        if gone := list(dict.fromkeys(sib['notRerun'])):
            rec['keptOpen'] = f"the retest has no row for {', '.join(gone)}: run them, or add them as NOT_TESTED, then finalize again"
            return
        if not rec['pass'] + sib['pass']:   # every check failed for another bug or was out of scope: nothing is proven (2 tasks closed so, 2026-12-21)
            new, out = ', '.join(rec['newIds']), ', '.join(rec['oosIds'])
            why = '; '.join(rec['known'] + ([f"{new}: {rec['bug'] or 'another bug'}"] if new else []) + ([f'{out}: out of scope'] if out else []))
            rec['keptOpen'] = f'no check passed ({why}): never closed as tested, retest after the fix'
            return
        if (held := self.moved(st)) != '':   # never closed unseen
            rec['keptOpen'] = held or 'its status could not be read: status kept, run finalize again'
            return
        cs = try_say(lambda: s(tracker.set_status(st['id'], self.close_status)), f"close {st['id']}")
        if s(cs).startswith('SKIPPED'):
            rec.update(ownPassed=True, keptOpen=f'own checks passed; it closes with its last open subtask (rollup): {cs}')
        elif cs is not None:
            rec['closed'] = True
        else:
            rec['keptOpen'] = 'the tracker refused the close (see warning)'

    # ---- 3. tracker per subtask, under one lock per run (siblings deadlocked)
    def post_results(self):
        from _kit.config import setting, vocab
        from pokey.lib.common import mem
        res, prev, item, tr, tt = self.res, self.prev, self.item, self.tr, self.tt
        rh = results_hash(res.get('checks'))
        self.out = {'report': self.rtype, 'folderId': self.map['folderId'], 'folderLink': self.map['folderLink'], 'files': self.map['files'], 'doc': self.doc_url, 'subtasks': [], 'watch': [],
                    'resultsHash': rh if not self.no_tracker and (self.force or not prev or prev.get('resultsHash') == rh) else prev.get('resultsHash')}   # a kept record keeps its hash: -Check names the correction
        self.close_status = tr.get('closeStatus') or 'closed'
        self.is_local = s(item.get('localEnv') or self.run.get('localEnv'))
        self.bug_list = s(tr.get('list')) or s(setting('tracker.list', ''))
        self.can_create = bool(self.bug_list) or tt == 'none' or bool(mem(mem((vocab() or {}).get('trackers'), tt), 'listless'))
        self.nt_hold = [s(v) for v in L(setting('qa.holdCauses', [])) if v]
        rel = take_lock('kit-finalize-' + paths.hash_text(self.run_dir.lower())[:16], 'qa.finalizeLockSec')   # one tracker step per run (siblings deadlocked)
        if not rel:
            from _kit.params import param
            raise RuntimeError(f"another finalize of {self.run_dir} held the tracker step for {param('qa.finalizeLockSec')} s (qa.finalizeLockSec): re-run finalize -Code {self.code}")
        try:
            subs = L(item.get('subtasks'))
            dups = item.get('dups') if isinstance(item.get('dups'), dict) else {}
            known = [s(t.get('id')).lower() for t in subs] + [s(v).lower() for v in dups.values()]
            self.orphans = [c for c in self.checks if s(c.get('subtask_id')).lower() not in known and not eq(c.get('result'), 'PASS')] if len(subs) > 1 else []   # no subtask_id: an orphan too
            for st in subs:
                self.post_subtask(st, subs, dups)
            self.save()
            self.update_indexes()
        finally:
            rel()
        return self.out

    def save(self):
        write_atomic(self.fin, dumps(self.out))

    def subtask_counts(self, st, subs, dups):
        """(rec, c): the subtask's record and its check groups (c: mine, all_fails, known_fails, own, news, unp, nt, pend, pass_, oos)."""
        from pokey.lib.common import mem
        checks = self.checks
        mine = [c for c in checks if len(subs) == 1 or eq(c.get('subtask_id'), st.get('id'))]   # one task: every row is its own, a wrong or missing id too
        dup_of = s(mem(dups, s(st.get('id'))))   # run.json dups share the primary's checks
        if not mine and dup_of:
            mine = [c for c in checks if eq(c.get('subtask_id'), dup_of)]
        rows, mine = mine, [c for c in mine if not self.ran_later(c, st.get('id'))]
        all_fails = [c for c in mine if eq(c.get('result'), 'FAIL')]
        known_fails = [c for c in all_fails if _known_bug(c)]
        scoped = [(c, own_scope(c, mine, st)) for c in all_fails if new_defect(c)]
        scoped = [(c, why) for c, why in scoped if why]
        news = [c for c in all_fails if new_defect(c) and not any(c is o for o, _ in scoped)]
        unp = [c for c in news if is_unproven(c)]
        news = [c for c in news if not is_unproven(c)]
        own = [c for c in all_fails if (not new_defect(c) and not _known_bug(c)) or any(c is o for o, _ in scoped)]
        for c, why in scoped:
            say(f"{st.get('id')}: {s(c.get('id'))} is the task's own failure ({why}): it fails the task, no [Bug]")
        nt_checks = [c for c in mine if eq(c.get('result'), 'NOT_TESTED')]
        pend_ids = [s(c.get('id')) for c in mine if eq(c.get('result'), 'PENDING')]
        nt, pend = len(nt_checks), len(self.left_pending(self.code, pend_ids, st.get('id'))) if pend_ids else 0
        pass_, oos = _cnt(mine, 'PASS') + _cnt(mine, 'PASS_WITH_NOTE'), _cnt(mine, 'OUT_OF_SCOPE')
        rec = {'id': st.get('id'), 'pass': pass_, 'total': len(mine), 'fail': len(own), 'newDefects': len(news), 'newIds': [s(c.get('id')) for c in news], 'oosIds': [s(c.get('id')) for c in mine if eq(c.get('result'), 'OUT_OF_SCOPE')],
               'known': [f"{s(c.get('id'))} -> {s(c.get('knownBug')).strip()}" for c in known_fails], 'notTested': nt, 'outOfScope': oos, 'pending': pend,
               'pendingIds': pend_ids, 'ranLater': len(rows) - len(mine), 'openIds': sorted(self.not_passed(rows)), 'notRerun': self.not_rerun(), 'ranIds': [s(c.get('id')) for c in mine if not eq(c.get('result'), 'PENDING')],
               'bug': None, 'closed': False, 'failedTesting': False, 'notTestedHold': len([c for c in nt_checks if s(c.get('cause')) in self.nt_hold]),
               'undeployed': len([c for c in nt_checks if s(c.get('cause')) == 'undeployed']), 'unproven': [c.get('id') for c in unp], 'failIds': [c.get('id') for c in own],
               'ntWhy': nt_reasons(nt_checks), 'ntRows': nt_checks}   # the exact blockers: owner ask, keptOpen, comment (owner 2026-12-07)
        return rec, {'mine': mine, 'all_fails': all_fails, 'known_fails': known_fails, 'own': own, 'news': news, 'unp': unp, 'nt': nt, 'pend': pend, 'pass_': pass_, 'oos': oos}

    def post_subtask(self, st, subs, dups):
        from _kit import tracker
        out, prev, target, try_say = self.out, self.prev, self.target, self.try_say
        rec, c = self.subtask_counts(st, subs, dups)
        news, pend = c['news'], c['pend']
        for u in c['unp']:   # supervise reads watch: one WATCH + a watchy triage per unproven finding
            out['watch'].append({'id': u.get('id'), 'task': st.get('id'), 'screen': u.get('screen'), 'env': target, 'observed': u.get('observed')})
        prev_rec = next((t for t in L(prev.get('subtasks')) if eq(t.get('id'), st.get('id'))), None) if prev else None
        if self.no_tracker:
            if prev_rec and not prev_rec.get('noTracker'):   # a dry run never overwrites a posted record
                out['subtasks'].append(prev_rec)
                return
            rec['noTracker'] = True
            out['subtasks'].append(rec)
            return
        kept = {k: prev_rec[k] for k in ('failedTesting', 'statusFallback', 'kidsLeft') if k in prev_rec} if prev_rec and prev_rec.get('failedTesting') else {}   # the status is set once
        attached = bool(prev_rec and prev_rec.get('attached'))   # the report is on the task: only its comment is missing
        if prev_rec and (prev_rec.get('noTracker') or prev_rec.get('commentFailed') or prev_rec.get('newerRun')):   # never posted: post it in full
            prev_rec = None
        retry = bool(news and prev_rec and prev_rec.get('bugError'))   # a tracker write failed: record the defects again (a re-run adds nothing twice)
        if prev_rec and not retry and (prev_rec.get('closed') or prev_rec.get('failedTesting')):   # keep the first run's record
            if prev_rec.get('kidsLeft'):
                self.fail_kids(prev_rec, st, again=True)
            out['subtasks'].append(prev_rec)
            return
        if newer := self.newer_run(st.get('id')):
            rec = {**(prev_rec or rec), 'newerRun': newer, 'keptOpen': f'nothing posted: run {newer} tested it later on {target}, its result stands'}
            lost = [s(i) for i in [*L(rec.get('failIds')), *L(rec.get('newIds'))]]
            warn(f"{st.get('id')}: {self.run_key} was tested before run {newer} on {target}: no comment, report or status written" + (f"; its failed checks {', '.join(lost)} are only in {self.d}/report.md" if lost else ''))
            out['subtasks'].append(rec)
            return
        rec['late'] = self.late_merges(st)
        if prev_rec and not retry:   # sibling re-run: re-resolve only
            from _kit.config import setting
            rec['bug'], rec['findings'] = prev_rec.get('bug'), prev_rec.get('findings')
            rec['bugError'] = ('new defects have no Item or [Bug] task' if news and not (rec['bug'] or rec['findings']) and s(setting('process.qaResult.newDefect', 'items')) != 'none' else None)
            out['subtasks'].append(rec)
            self.resolve_outcome(rec, st, pend)
            self.save()
            return
        text = self.qa_text(st, rec, c)
        if not step_on('steps.test.comment'):   # no result comment or attachment; the status rule below still runs
            posted = rec['commentOff'] = True
        elif self.report_file and not attached:
            posted = try_say(lambda: tracker.attach_or_link(st['id'], self.report_file, text, 'qa-result', re.sub(r'^(?!https?://).*', '', s(self.map.get('folderLink'))),
                                                         key=f'{self.report_key}:qa-report-file') or True, f"post the report on {st.get('id')}")
            if isinstance(posted, dict) and posted.get('commentFailed'):
                attached, posted = True, None
        else:   # edits the last result comment
            text += f' (attached: {os.path.basename(self.report_file)})' if attached else ''
            posted = try_say(lambda: tracker.set_comment(st['id'], 'qa-result', text) or True, f"comment on {st.get('id')}")
        out['subtasks'].append(rec)
        if not posted:   # comment failed: post next run
            rec.update({'attached': True} if attached else {})
            rec.update(kept, commentFailed=True, keptOpen='the results comment was not posted (see warning): re-run finalize')
            self.save()
            return
        self.save()
        if kept:   # only the defects or the comment were missing
            rec.update(kept)
            if rec.get('kidsLeft'):
                self.fail_kids(rec, st, again=True)
        else:
            self.resolve_outcome(rec, st, pend)
        self.save()

    def qa_text(self, st, rec, c):
        """The result comment (formats/qa-result.json); new defects are recorded first (Items, [Bug]) so it names them."""
        from _kit.markdown import format_doc
        from pokey.lib.common import task_doc_link
        news, pend, oos = c['news'], c['pend'], c['oos']
        sib = self.sibling_hold(st.get('id'))   # one comment per task: the other items' rows too
        own = f'{self.code}/' if sib['shown'] else ''
        icon = '❌' if c['all_fails'] or sib['red'] else '⚠️' if c['nt'] or pend or sib['notTested'] or sib['pending'] or not c['pass_'] + sib['shownPass'] else '✅'
        n_pass, n_all, oos_all, pend_all = c['pass_'] + sib['shownPass'], len(c['mine']) - oos + sib['shownTotal'], oos + sib['outOfScope'], pend + sib['pending']
        ids = lambda xs: [own + s(c.get('id')) for c in xs]   # formats/qa-result.json: one line; details live in the doc
        qa = {'icon': icon, 'retest': bool(self.item.get('retest')), 'env': self.target, 'date': self.date, 'pass': n_pass, 'total': n_all, 'fails': ids(c['own']) + sib['fails'],
              'untested': [own + s(w) for w in rec['ntWhy']] + sib['ntWhy'], 'oos': oos_all or '', 'unproven': ids(c['unp']) + sib['unproven'], 'pend': pend_all or '', 'late': [s(v) for v in rec['late']],
              'known': [f"{own}{s(k.get('id'))} ({s(k.get('knownBug')).strip()})" for k in c['known_fails']] + sib['known']}
        qa.update({k: v for k, v in (('findings', sib['findings']), ('bug', ', '.join(sib['bugs'])), ('defects', sib['defects']), ('kept', sib['kept'])) if v})
        if (c['all_fails'] or oos) and not (c['pass_'] or c['own'] or c['nt'] or pend or any(sib[k] for k in ('pass', 'fail', 'notTested', 'pending'))):   # the reader sees why it does not close
            qa.update(noPass=True, oos=f"{oos} ({', '.join(rec['oosIds'])})" if oos and not sib['outOfScope'] else oos_all or '')
        if news:
            b = self.try_say(lambda: self.add_new_defects(st, news), 'record the new defects (Items, [Bug])') or {}
            oth = [n for n in news if eq(n.get('defect'), 'other')]
            if b.get('none'):
                qa.update(defects=ids(news) + sib['defects'], kept=True)
            elif b.get('items') is None or b.get('missing'):
                rec['bugError'] = f"new defects {', '.join(b.get('missing') or ids(news))} not recorded (see warning)"
                warn(f"{st.get('id')}: new defects {', '.join(b.get('missing') or ids(news))} have no Item or [Bug] - task kept open")
            if b.get('items'):
                rec['findings'] = b['items']
                qa['findings'] = list(dict.fromkeys([*b['items'], *sib['findings']]))
            if b.get('bugs'):
                rec['bug'] = ', '.join(b['bugs'])
                qa.update(defects=ids(oth) + sib['defects'], bug=', '.join(dict.fromkeys([rec['bug'], *sib['bugs']])))   # one link: the report
        doc = ' · '.join(['the report' if self.report_file else self.doc_url, *sib['docs']])   # a kept file: attach_or_link links it; its path and name are never posted
        if self.x['h_doc'] and task_doc_link(st.get('id')) is True:   # testing doc links live only in the description
            qa['inDoc'] = True
        else:
            qa['doc'] = doc
        try:
            return format_doc('qa-result', qa)
        except Exception as e:   # one bad format never stops the other subtasks
            warn(f"{st.get('id')}: qa-result format failed: {e}")
            return f"{icon} {n_pass} of {n_all} checks pass. Screenshots and evidence: {doc}"

    # ---- 4. indexes (STATE.md) spare re-reading tracker / run folder; tested = results.json time (prepare compares deploys with it)
    def update_indexes(self):
        from _kit.jsonio import read_state, update_task_index, write_state
        from _kit.locks import locked
        d, code, leaf, out, target, doc_url = self.d, self.code, self.leaf, self.out, self.target, self.doc_url
        tested_at = self.tested_at()
        for r in [r for r in out['subtasks'] if r.get('id')]:
            er = {'env': target, 'run': leaf, 'code': code, 'pass': int(r.get('pass') or 0), 'fail': int(r.get('fail') or 0), 'notTested': int(r.get('notTested') or 0),
                  'pending': int(r.get('pending') or 0), 'tested': tested_at, 'failIds': L(r.get('failIds')), 'bug': s(r.get('bug')), 'doc': doc_url, 'at': paths.kit_stamp(),
                  'newDefects': int(r.get('newDefects') or 0), 'known': len(L(r.get('known'))), 'unproven': len(L(r.get('unproven'))), **{k: True for k in ('noTracker', 'commentFailed') if r.get(k)}}
            try:
                update_task_index(s(r['id']), lambda t, er=er: t.update(envRuns=[e for e in L(t.get('envRuns')) if not (e.get('run') == leaf and e.get('code') == code)] + [er]))
            except Exception as e:
                warn(f"task index {r['id']}: {e}")
        rix = osp.join(self.run_dir, 'index.json')
        try:
            with locked(rix):
                ri = read_state(rix) or {'run': leaf, 'env': target, 'items': {}}
                if not isinstance(ri.get('items'), dict):
                    ri['items'] = {}
                ri['items'][code] = {'tasks': [r.get('id') for r in out['subtasks']], 'doc': doc_url, 'pubKey': self.x['pub_key'],
                                     'pass': sum(int(r.get('pass') or 0) for r in out['subtasks']), 'fail': sum(int(r.get('fail') or 0) for r in out['subtasks']), 'at': paths.kit_stamp()}
                write_state(rix, ri)
        except Exception as e:
            warn(f'run index {rix}: {e}')
