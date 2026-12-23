"""usage (bossy/lib/usage.py): context flags, the re-read and build-log meters, the context fix's reflog day, handoffs that close,
hot and cold run files, the usage limit, launch -Check's model override, a local model's budget row and its served context.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area usage. Exit codes: pytest's (0 pass, 1 a test failed)."""
import datetime, json, os, re, time
import os.path as osp

import pytest

from bossy.lib import supervise_stats as ss, supervise_tick   # supervise_stats.py: its page CSS is checked by ui-check, not here
from helpers import kitfn, set_json


def test_context_flags_watch_live_agents_only(kit_env, monkeypatch):   # KA8-25: a left board row flags nothing
    from bossy.lib import usage_context as usage
    st = {'cx': {**usage.new_context_rec(), 'n': 1, 'top': ['90000|1|huge.log'], 'last': 1000, 'rr': [0, ''], 'w': [0] * 6}, 'role': 'devy', 'label': 'devy-1', 'tf': 'D:/t/agent-1.jsonl', 'result': 'running'}
    now = datetime.datetime.now(datetime.timezone.utc)
    for status, seen in (('active', True), ('left', False)):
        monkeypatch.setattr(usage, 'read_json_files', lambda *a, s=status: [{'transcript': 'D:\\t\\agent-1.jsonl', 'status': s}])
        assert any('devy-1' in f['what'] for f in usage.context_flags([dict(st)], now)) is seen, status
    big = [{**st, 'label': f'devy-{i}', 'tf': f'D:/t/agent-{i}.jsonl', 'cx': {**st['cx'], 'top': ['90000|5|Bash cd D:/k && python -X utf8 D:/k/w/res.py report']}} for i in range(5)]
    act = ' '.join(f['action'] for f in usage.context_flags(big, now) if 'results over' in f['what'])
    assert 'top: Bash res.py 5' in act, act   # the oversized command named by its script, not 'python'
    sized = lambda n, t: [{**x, 'cx': {**x['cx'], 'top': [f'{t}|5|Bash git diff']}} for x in big[:n]]
    acts = lambda ss: [supervise_tick.flag_key(f['what']) for f in usage.context_flags(ss, now) if 'results over' in f['what']]
    monkeypatch.setattr(usage, 'fparam', lambda k, *a, real=usage.fparam: 6394.0 if k == 'usage.context.bigResultTokens' else real(k, *a))
    assert not acts(sized(5, 7400)) and not acts(sized(2, 8000))   # what the Bash tool lets through; 1,000 tokens over in all
    assert acts(sized(2, 9000)) and not acts(sized(1, 90000))   # tokens decide, once it repeats
    assert acts(sized(2, 9000)) == acts(sized(3, 12000))   # one flag while its numbers move: an ack holds


def test_reread_meter_counts_unchanged_results_only(kit_env):
    # a re-shot screen under one name and a failed Read are no re-reads (the guard's count); the same body three times is
    import json
    from bossy.lib import usage_context as usage
    cx = usage.new_context_rec()

    def read(n, body, err=False):
        usage.step_context_line(cx, json.dumps({'type': 'assistant', 'timestamp': '2026-12-09T04:11:21Z', 'message': {'content': [
            {'type': 'tool_use', 'id': f't{n}', 'name': 'Read', 'input': {'file_path': 'D:/q/shot.png', 'limit': 1}}]}}, separators=(',', ':')))
        res = {'type': 'tool_result', 'content': body, 'is_error': True, 'tool_use_id': f't{n}'} if err else {'tool_use_id': f't{n}', 'type': 'tool_result', 'content': body}
        usage.step_context_line(cx, json.dumps({'type': 'user', 'message': {'content': [res]}, 'uuid': f'u{n}', 'timestamp': f'2026-12-09T04:1{n}:00Z'}, separators=(',', ':')))
    for n, body in enumerate(('missing', 'missing'), 1):
        read(n, body, err=True)
    for n, body in enumerate(('shot v1', 'shot v2', 'shot v3'), 3):
        read(n, body)
    assert cx['rmax'][0] == 1
    for n in (6, 7):
        read(n, 'shot v3')
    assert cx['rmax'][0] == 3 and cx['rmax'][1] == 'D:/q/shot.png'
    # a parallel batch: the same body before a normal and before a failed Bash result is still a re-read
    for n, nxt in ((8, {'tool_use_id': 'b8', 'type': 'tool_result', 'content': 'ok'}), (9, {'type': 'tool_result', 'content': 'boom', 'is_error': True, 'tool_use_id': 'b9'})):
        usage.step_context_line(cx, json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f't{n}', 'name': 'Read', 'input': {'file_path': 'D:/q/shot.png', 'limit': 1}},
                                                                                           {'type': 'tool_use', 'id': f'b{n}', 'name': 'Bash', 'input': {'command': 'ls'}}]}}, separators=(',', ':')))
        usage.step_context_line(cx, json.dumps({'type': 'user', 'message': {'content': [{'tool_use_id': f't{n}', 'type': 'tool_result', 'content': 'shot v3'}, nxt]}}, separators=(',', ':')))
    assert cx['rmax'][0] == 5


def test_context_categories_of_commands_and_paths(kit_env):
    """A pasted log: kit_tests.py only when python runs it; a build whose output is cut, filed or silent pastes none. Categories: a kit script's
    output is no instruction; an item's guide is task input, other run files kit output; a kit worktree's file is code."""
    from bossy.lib import usage_context as uc
    assert [uc.pastes_log(c) for c in ('cd /d/wt && python -X utf8 kitlib/tests/kit_tests.py', '"C:/Py/python.exe" "D:/k t/kit_tests.py" --area x', 'py -3.13 kitlib/tests/kit_tests.py',
                                       'python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/tests/kit_tests.py')] == [True, True, True, False]
    for c in ('python kitbag.py lint 2>&1 | tail -1; python bossy.py resume -All', 'python kitbag.py lint > lint.txt 2>&1; tail -5 lint.txt', 'mvn test &>out.log',
              'for f in a.py; do python -m py_compile $f || echo BAD; done; git add -A', 'git diff -- a.py kitlib/tests/kit_tests.py'):   # a path after another .py runs nothing
        assert not uc.pastes_log(c), c
    for c in ('python kitbag.py lint 2>/dev/null', 'mvn -q test 2>&1', 'mvn test > b.log 2>&1; cat b.log', 'mvn test 2>&1 | grep -v DEBUG'):
        assert uc.pastes_log(c), c
    cat = lambda c: uc.context_cmd_cat(c)[0]
    assert [cat(c) for c in ('cd k && python kitbag.py note inject --role x', 'python bossy.py board join -Type x', 'python -c "print(open(\'k/SKILL.md\').read()[:900])"', 'python kit_tests.py --area x',
                             'mvn -q test', 'grep -n x a.java', 'make thing')] == [uc.KI, uc.KO, uc.KI, uc.KO, uc.BT, uc.CD, uc.OT]
    for c in ('sed -n 1,80p kitlib/bossy/kitbag.py', 'git diff HEAD -- kitlib/crafty/crafty.py', 'cat web-ui/ng-package.json', "grep -rn 'note inject' skills/"):   # a read names scripts, it runs none
        assert cat(c) == uc.CD, c
    for c in ('cd k; git log -2; git diff -- kitlib/tests/kit_tests.py', 'cd k && git grep -n "a|b" -- kitlib/bossy/kitbag.py | grep -v x; ls',
              'cd k; git log -2; git diff -- a.py kitlib/bossy/kitbag.py'):   # 10% of the self-check output was code (2026-12-23)
        assert cat(c) != uc.KO, c
    for c in ('K=D:/k/kitlib/bossy/kitbag.py; python -X utf8 $K lint', 'timeout 60 python3 -X utf8 "D:/my k/kitbag.py" lint; git diff a.py', "cd k; for x in a b; do python -X utf8 kitbag.py flow --impact $x; done"):
        assert cat(c) == uc.KO, c
    assert uc.context_cmd_cat('python -X utf8 k/kitbag.py sections --show skills/crafty/SKILL.md Steps') == (uc.KI, 'show crafty/SKILL.md')   # a doc's part is an instruction
    for c in ('git commit -m "use sections --show skills/crafty/SKILL.md"', 'python D:/w/.kit-worktrees/a/kitbag.py sections --show skills/crafty/SKILL.md Steps'):   # only named; a kit under work
        assert cat(c) != uc.KI, c
    lint, diff = '- [x] 0 issues\n a.py says so\n', 'diff --git a/a.py b/a.py\nindex 1..2\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n'
    ci = lambda cmd, tx: uc.context_chain_items(*(p := uc.context_pend('Bash', {'command': cmd}))[:2], p[5], tx)
    assert ci('python kitbag.py lint; git diff; git grep -n q', lint + diff + 'done\nk/a.py:12:q\n') == [(uc.KO, 'kitbag lint', lint + 'done\n'), (uc.CD, 'shell reads', diff + 'k/a.py:12:q\n')]
    assert ci('git diff; python kitbag.py lint', diff + '- [ ] ERROR one\n  detail\n') == [(uc.KO, 'kitbag lint', '- [ ] ERROR one\n  detail\n'), (uc.CD, 'shell reads', diff)]   # the hunk's own count ends it
    for c in ('python kitbag.py lint', 'python kitbag.py lint | grep py', 'git diff --stat; python kitbag.py lint'):
        assert ci(c, 'a.py:12: bad\n') == [(uc.KO, 'kitbag lint', 'a.py:12: bad\n')], c   # a script's own finding stays its output
    assert [uc.context_path_cat(p)[0] for p in ('D:/w/.claude/.state/qa-runs/r/guides/T1.md', 'D:/w/.claude/.state/qa-runs/r/run.json', 'D:/w/.claude/skills/x/SKILL.md', 'D:/w/.kit-worktrees/a-.claude/skills/x/SKILL.md',
                                                'D:/w/app/AGENTS.md', 'D:/w/app/a.java')] == [uc.TI, uc.KO, uc.KI, uc.CD, uc.PO, uc.CD]


def test_ledger_items_sum_to_each_calls_exact_size(kit_env, tmp_path, monkeypatch):
    """Two calls, late tool schemas, a chained note inject, a compaction: every call's categories sum to its size, kit instructions added after
    the start count in bytes / 4 until the compaction, and the ledger verb's items sum to the same total."""
    from bossy.lib import usage_context as uc
    d = tmp_path / 's' / 'subagents'
    d.mkdir(parents=True)
    f, now = d / 'agent-a1.jsonl', datetime.datetime.now(datetime.timezone.utc)
    ts = now.strftime('%Y-%m-%dT%H:%M:%S.000Z')
    ln = lambda **o: json.dumps({'timestamp': ts, **o}, separators=(',', ':')) + '\n'   # noqa: E731
    call = lambda i, ctx, out, th, *b: ln(type='assistant', message={'id': f'msg_{i}', 'model': 'm', 'content': list(b), 'usage': {'input_tokens': 10, 'cache_read_input_tokens': ctx - 10, 'output_tokens': out, 'output_tokens_details': {'thinking_tokens': th}}})   # noqa: E731
    use = {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'python kitbag.py note inject --role x; python bossy.py board join -Type x'}}
    doc = {'type': 'tool_use', 'id': 't2', 'name': 'Read', 'input': {'file_path': 'D:/w/.kit-worktrees/a-.claude/skills/x/SKILL.md'}}
    notes = '## notes: x\n- [a-note] ' + 'n' * 400 + '\n**Why:** y\nboard: nobody else ' + 'b' * 200
    first = [ln(type='attachment', attachment={'type': 'prompt_snapshot', 'systemPrompt': ['You are x', 'env']}), ln(type='user', message={'content': 'do the task ' * 20}), call(1, 9000, 300, 100, use, doc)]
    tools = ln(type='attachment', attachment={'type': 'prompt_snapshot', 'systemPrompt': ['You are x', 'env'], 'tools': [{'name': 'Bash', 'description': 'd' * 4000}]})
    rest = [ln(type='user', message={'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': notes}, {'type': 'tool_result', 'tool_use_id': 't2', 'content': 'd' * 800}]}), call(2, 9900, 50, 0)]
    tail = [ln(type='system', subtype='compact_boundary'), ln(type='user', isCompactSummary=True, message={'content': 'sum'}), call(3, 5000, 5, 0)]
    f.write_text(''.join(first), encoding='utf-8')
    rec, step = {'off': 0}, lambda more: (f.open('a', encoding='utf-8').write(more), rec.update(off=f.stat().st_size), uc.update_context_file(str(f), rec, [10 ** 9]))   # noqa: E731
    step('')
    step(tools + ''.join(rest))
    cx = rec['cx']
    assert (cx['n'], sum(cx['car'])) == (2, 18900) and abs(sum(cx['live']) - 9900 - 50) < 1 and cx['live'][uc.TH] == 100 and cx['live'][uc.CC] > 1000
    assert cx['live'][uc.KO] > 90 and cx['live'][uc.CD] > 300 and 300 < cx['kl'] < 330   # the notes are instructions, the board lines kit output, a worktree's kit doc code; the cap counts the doc too
    assert uc.instr_live(str(f)) == cx['kl'] + uc.instr_cap(0)['start']
    step(''.join(tail))
    assert sum(cx['car']) == 23900 and cx['kl'] == 0 and cx['live'][uc.CC] > 1000 and uc.context_summary(cx)['cmp'] == 1
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(tmp_path))
    led = uc.context_ledger(now - datetime.timedelta(hours=1), now + datetime.timedelta(hours=1))
    assert led.exact['agent'][:2] == [3, 23900] and round(sum(v[3] for v in led.items.values())) == 23900
    assert {it for _, _, it in led.items} >= {'tool schema Bash', 'note a-note', 'chained after note inject', 'tool input Bash', 'thinking', 'unexplained after a compaction'}


def test_context_tip_rows_parse_on_the_page(kit_env):
    """The hover card draws the carried lines as a table: each parses with the page's ROW regex, a 1B+ value too; a stat tile keeps its B."""
    import re
    from bossy.lib import usage_context as usage
    cx = usage.new_context_rec()
    js = ss.POPOVER_JS_BODY
    row = re.compile(js[js.index('var ROW=/') + 9:js.index('$/,', js.index('var ROW=/')) + 1])
    tip = usage.context_tip({**cx, 'n': 9, 'car': [1.3e9, 3.6e8, 9.3e8, 0, 3.3e5, 3.8e8, 5e4, 1.5e8, 4e8, 1e8, -2e7], 'add': [3.2e7] * 3 + [0] + [3.2e7] * 7}).split('\n')
    lines = tip[tip.index('carried (re-sent each call) · added:') + 1:]
    assert lines[0].startswith('kit instructions 1.3B (') and lines[-1].startswith('unexplained 0 (0%)') and len(lines) == 10 and all(row.match(x) for x in lines), lines
    assert ' · kit 46% · ' in tip[0]
    tile = re.compile(js[js.index('TILE=/') + 6:js.index('$/,', js.index('TILE=/')) + 1])
    assert tile.match('start 1.3B').groups() == ('start ', '1.3B', None, '')


def test_wait_meter_counts_wait_turns_with_their_cache(kit_env):
    """kitbag.py cost --waits: a Monitor, a sleep or an until-loop turn counts with the cache it re-read; other calls do not."""
    from bossy.lib import usage
    now = usage.datetime.datetime.now(usage.datetime.timezone.utc)
    tr, day, ts = osp.join(str(kit_env), 'w.jsonl'), now.astimezone().strftime('%Y-%m-%d'), now.strftime('%Y-%m-%dT%H:%M:%S.000Z')
    with open(tr, 'w', encoding='utf-8') as fh:
        for n, (name, inp) in enumerate((('Monitor', {'command': 'tail -f x'}), ('Bash', {'command': 'sleep 20'}), ('Bash', {'command': 'until x; do y; done'}), ('Bash', {'command': 'ls'}),
                                         ('Bash', {'command': 'git log --until=x'}), ('Bash', {'command': 'sleep 5'}))):   # the last: msg_2's second block, one turn
            fh.write(json.dumps({'type': 'assistant', 'timestamp': ts, 'message': {'id': f'msg_{2 if n == 5 else n}', 'model': 'm', 'usage': {'cache_read_input_tokens': 100},
                                 'content': [{'type': 'tool_use', 'id': f'w{n}', 'name': name, 'input': inp}]}}, separators=(',', ':')) + '\n')
    rec = usage.update_usage_file(tr, None, [10 ** 9])
    assert rec['wd'] == {day: [3, 300]}
    usage.jsonio.write_atomic(usage.paths.kit_path('usage-cache', create=True), json.dumps({'files': {tr: rec}}))
    assert usage.wait_days() == [(day, 3, 300)]


@pytest.mark.real
def test_context_fix_counts_from_its_reflog_day(kit_env):
    # a context fix counts from when this clone's HEAD got it (reflog), not its commit date: older agents ran the old categories
    from bossy.lib import usage, usage_context
    from helpers import git
    src = osp.join(osp.dirname(kit_env), 'origin')
    g = lambda d, *a, **e: git(d, *a, env=e)
    for d in (src, str(kit_env)):
        os.makedirs(d, exist_ok=True)
        g(d, 'init', '-q')
    for m, at in (('base', '2019-01-01T00:00:00Z'), ('fix(context,tracker): x', '2020-01-01T00:00:00Z')):
        g(src, 'commit', '-q', '--allow-empty', '-m', m, GIT_COMMITTER_DATE=at)
        g(str(kit_env), 'pull', '-q', '--ff-only', src, 'HEAD')   # the clone gets each today
    assert usage._live_since('HEAD') > '2020-01-02' and usage._live_since('HEAD~1').startswith('2019')   # older than the reflog: its commit time
    assert usage._git('log', '-1', '-E', f'--grep={usage_context.CTX_FIX_GREP}', '--format=%s').strip() == 'fix(context,tracker): x'   # a multi-scope fix counts


def test_a_handoff_with_no_run_closes_when_its_id_rejoins(kit_env, monkeypatch):
    from bossy.lib import board as usage
    ho = {'agent': 'briefy-5', 'run': '', 'type': 'briefy', 'session': 's1', 'beat': '2026-12-09T11:41:00Z', 'handoffBrief': 'resume-r1.md', 'joined': '2026-12-09T11:00:00Z'}
    nx = {'agent': 'briefy-5', 'run': 'r1', 'type': 'briefy', 'session': 's2', 'beat': '2026-12-10T05:09:00Z', 'joined': '2026-12-10T05:07:00Z'}
    monkeypatch.setattr(usage.util, 'now', lambda: datetime.datetime(2026, 12, 10, 6, tzinfo=datetime.timezone.utc))
    monkeypatch.setattr(usage, 'handoff_done', lambda *a: '')
    wt = {**ho, 'agent': 'kitty-3', 'run': 'small-5', 'type': 'kitty', 'worktrees': ['D:\\w\\kitty-5b-.claude', 'D:/w/slots/a']}   # another id and run in its kit worktree took it (12-23)
    heir = {**nx, 'agent': 'kitty-6', 'run': 'small', 'type': 'kitty', 'worktrees': ['D:/w/kitty-5b-.claude'], 'status': 'left'}
    slot, rev = {**heir, 'worktrees': ['D:/w/slots/a']}, {**heir, 'type': 'revy'}   # a pool slot is leased again; a reviewer continues nothing
    for rows, want in (([ho], ['briefy-5']), ([ho, nx], []), ([wt, heir], []), ([wt, slot], ['kitty-3']), ([wt, rev], ['kitty-3'])):
        monkeypatch.setattr(usage, 'read_json_files', lambda *a, rows=rows: rows)
        assert [h['agent'] for h in usage.handoffs(24)] == want


def test_the_agent_that_claims_a_handed_over_worktree_gets_its_brief(kit_env, tmp_path, capsys):
    """At its join or by a later board check, under another id and run: the brief is named once and the handoff taken."""
    from bossy.lib import board, usage
    d, stamp = usage.paths.kit_path('board', create=True), usage.paths.kit_stamp()
    for n, claim_at_join in ((1, True), (2, False)):
        wt, f = str(tmp_path / f'kitty-h{n}-.claude'), usage.osp.join(d, f'old{n}.json')
        os.mkdir(wt)   # a gone worktree counts as landed
        usage.jsonio.write_state(f, {'agent': f'kitty-3{n}', 'type': 'kitty', 'session': f'old{n}', 'run': f'small-{n}', 'status': 'left', 'beat': stamp, 'joined': stamp, 'handoffBrief': f'D:/h{n}.md', 'worktrees': [wt]})
        assert board.board('join', agent=f'kitty-6{n}', type_='kitty', run=f'late-{n}', subject='x', worktrees=[wt] if claim_at_join else []) == 0
        out = capsys.readouterr().out
        assert (f'D:/h{n}.md' in out) is claim_at_join, out
        tok = next(r['session'] for r in board.rows() if r['agent'] == f'kitty-6{n}')
        assert board.board('check', worktree=wt, session=tok) == 0
        assert (f'D:/h{n}.md' in capsys.readouterr().out) is not claim_at_join and usage.jsonio.read_json(f)['continuedBy'] == tok


def test_a_handoff_closes_when_its_items_mrs_all_merged(kit_env):
    import importlib
    from bossy.lib import board, usage
    ho = {'agent': 'devy-2', 'run': 'r9', 'items': 'T7', 'beat': '2026-12-11T05:00:00Z'}   # tracker not yet promoted: the merge is enough
    assert board.handoff_done(ho, [ho], {'tasks': {'T7': {'allMergedAt': '2026-12-11T05:30:00Z'}}}) == 'items T7 merged'
    # usage.py re-exports the names moved to board.py, budget.py, launch.py, outcomes.py, usage_context.py and usage_page.py
    assert all(getattr(usage, n) is getattr(importlib.import_module(m), n) for m, ns in usage._MOVED.items() for n in ns)
    with pytest.raises(AttributeError):   # an unknown name still raises
        vars(usage)['__getattr__']('no_such_name')


def test_usage_runs_split_hot_and_cold_files(kit_env):
    """Runs older than the day go to a cold file that is rewritten only when it changes; read_runs merges both."""
    import datetime
    from bossy.lib import usage
    f, day = osp.join(kit_env, 'r.runs.json'), datetime.datetime(2026, 12, 9, tzinfo=datetime.timezone.utc)
    runs = [{'id': 'new', 'lastAt': '2026-12-09T08:00:00Z'}, {'id': 'old', 'lastAt': '2026-12-01T08:00:00Z'}, {'id': 'live'}]
    usage.write_runs(f, runs, day)
    cold = osp.join(kit_env, 'r.runs.cold.json')
    t = int(time.time()) - 10   # recent: write_atomic touches an unchanged file only after 5 min
    os.utime(cold, (t, t))
    usage.write_runs(f, [{'id': 'newer', 'lastAt': '2026-12-09T09:00:00Z'}] + runs, day)
    assert [x['id'] for x in usage.read_runs(f)] == ['newer', 'new', 'old', 'live'] and os.stat(cold).st_mtime == t
    usage.write_runs(f, runs[:2], day)
    hot = open(f, encoding='utf-8').read()
    usage.write_runs(f, runs[:1], day + datetime.timedelta(days=1))   # the next day: 'new' went cold
    open(f, 'w', encoding='utf-8').write(hot)   # a reader between the two writes: yesterday's hot, today's cold
    assert [x['id'] for x in usage.read_runs(f)] == ['new']


# ---- usage limit (owner 2026-11-26): two agents of two runs hit one weekly limit -> ONE ACT; a 4 h old one none
def test_usage_limit(kit_env, tmp_path, monkeypatch):
    flags = kitfn('bossy.lib.usage', 'supervise_flags_usage_limit')
    txt = tmp_path / 'txul'
    for wf, model, age in (('wf_ul1', 'claude-m-a', 0), ('wf_ul2', 'claude-m-b', 0), ('wf_ul3', 'claude-m-c', 240)):
        d = txt / 's1' / 'subagents' / 'workflows' / wf
        d.mkdir(parents=True)
        f = d / 'agent-a1.jsonl'
        jl = lambda o: json.dumps(o, separators=(',', ':')) + '\n'   # noqa: E731  transcripts are compact JSON lines
        f.write_text(jl({'type': 'assistant', 'message': {'model': model, 'content': [{'type': 'text', 'text': 'work'}]}}) +
                     jl({'type': 'assistant', 'message': {'model': '<synthetic>', 'content': [{'type': 'text', 'text': "You've hit your weekly limit · resets Dec 2, 8:30am (UTC)"}]},
                         'apiError': 'usage_limit_reached'}), encoding='utf-8')
        t = (datetime.datetime.now() - datetime.timedelta(minutes=age)).timestamp()
        os.utime(f, (t, t))
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(txt))
    out = [f"{x['level']}|{x['what']}|{x['who']}" for x in flags()]
    assert out == ["ACT|USAGE LIMIT: You've hit your weekly limit · resets Dec 2, 8:30am (UTC)|claude-m-a, claude-m-b in run(s) wf_ul1, wf_ul2"], out


# ---- S2 + handoff points: launch -Check writes a live override into the args; a local model's own budget row
CFG = {'models': {'override': {'model': 'm-all', 'until': '2026-11-30T00:00+05:30'}, 'local': {'baseUrl': 'http://localhost:1235'}},   # the local proxy
       'budget': {'models': [{'match': 'moe-35b', 'row': 'local-moe'}, {'match': 'dense-27b', 'row': 'local-dense'}]}}


@pytest.fixture
def s2(kit_env, monkeypatch, tmp_path):
    set_json(osp.join(kit_env, 'skills', 'crafty', 'kit.local.json'), CFG)
    import _kit.config
    _kit.config.reload()
    for k, v in {'KIT_TOOL': 'claude', 'KIT_NOW': '2026-11-29T23:59+05:30'}.items():
        monkeypatch.setenv(k, v)
    for k in ('KIT_LOCAL_CTX', 'LLAMA_ARG_CTX_SIZE', 'OLLAMA_CONTEXT_LENGTH'):
        monkeypatch.delenv(k, raising=False)
    args = tmp_path / 'sc-args.json'
    args.write_text('{"runDir":"C:/runs/G","items":[]}')
    return str(args)


def _row(b):
    return f"{b['row']}|{b['budget']}|{b['handoff']}"


def test_s2_launch_override(s2):
    add = kitfn('bossy.lib.launch', 'add_launch_override')
    first, second = add(s2), add(s2)   # the note line once, then nothing to write
    sa = json.load(open(s2, encoding='utf-8'))
    t = sa['config']['tiers']
    assert re.match('MODEL OVERRIDE m-all', first or '') and second is None
    assert (t['fast'], t['balanced'], t['strong'], sa['runDir']) == ('m-all', 'm-all', 'm-all', 'C:/runs/G')
    assert kitfn('bossy.lib.launch', 'add_resume_config')('{"a":1}', 'learny.js') == '{"a":1}'   # only buildy / testy args get a config


def test_budget_local_rows(s2):
    bud = kitfn('bossy.lib.budget', 'budget')
    assert _row(bud(tool='local', model='moe-35b-a3b', role='devy')) == 'local-moe|200000|160000'
    assert _row(bud(tool='local', model='local/dense-27b', role='devy')) == 'local-dense|64000|51200'
    assert _row(bud(tool='local', model='tiny-4b')) == 'local|32000|25600'


def test_budget_local_by_base_url(s2, monkeypatch):
    """A claude-named model behind the telecode proxy budgets as the local MoE row; a cloud URL stays claude."""
    bud = kitfn('bossy.lib.budget', 'budget')
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'http://localhost:1235')
    assert _row(bud(tool='claude', model='claude-opus-x', role='devy')) == 'local-moe|200000|160000'
    assert _row(bud(model='claude-opus-x')) == 'local-moe|200000|160000'
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://api.anthropic.com')
    assert _row(bud(tool='claude', model='claude-opus-5-5', role='checky')) == 'claude-1m|967000|400000'


def test_budget_served_context(s2, monkeypatch):
    bud = kitfn('bossy.lib.budget', 'budget')
    monkeypatch.setenv('KIT_LOCAL_CTX', '64000')
    bm = bud(tool='local', model='moe-35b-a3b')
    assert _row(bm) == 'local-moe|64000|51200'
    assert re.match(r'CONTEXT MISMATCH: moe-35b-a3b serves 64000 tokens, budget\.defaults\.local-moe\.tokens says 200000', bm.get('mismatch') or '')
    monkeypatch.setenv('KIT_LOCAL_CTX', '200000')
    assert not bud(tool='local', model='moe-35b-a3b').get('mismatch')
