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
    output is no instruction; an item's guide is task input, other run files kit work files; a kit worktree's file is code."""
    from bossy.lib import usage_context as uc
    assert [uc.pastes_log(c) for c in ('cd /d/wt && python -X utf8 kitlib/tests/kit_tests.py', '"C:/Py/python.exe" "D:/k t/kit_tests.py" --area x', 'py -3.13 kitlib/tests/kit_tests.py',
                                       'python -X utf8 kitlib/bossy/kitbag.py flow --impact kitlib/tests/kit_tests.py')] == [True, True, True, False]
    for c in ('python kitbag.py lint 2>&1 | tail -1; python bossy.py resume -All', 'python kitbag.py lint > lint.txt 2>&1; tail -5 lint.txt', 'mvn test &>out.log',
              'for f in a.py; do python -m py_compile $f || echo BAD; done; git add -A', 'git diff -- a.py kitlib/tests/kit_tests.py'):   # a path after another .py runs nothing
        assert not uc.pastes_log(c), c
    assert not uc.pastes_log('python patches.py > fixes.patch; wc -l fixes.patch; cat fixes.patch')   # a filed output that is no build's
    for c in ('python kitbag.py lint 2>/dev/null', 'mvn -q test 2>&1', 'mvn test > b.log 2>&1; cat b.log', 'mvn test 2>&1 | grep -v DEBUG'):
        assert uc.pastes_log(c), c
    for c in ('python crafty.py gate -Cmd "yarn test && yarn build" -Log b.log', "cat > f.py <<'EOF'\nx = 'yarn test'\nEOF\npython f.py", 'python kit_tests.py --help',
              'python crafty.py check -Dir d -Step test', 'python kitbag.py lint; git diff -- a.py'):
        assert not uc.pastes_log(c), c
    for c in ('python crafty.py gate -Cmd "yarn test && yarn build"', 'python crafty.py gate -Cmd "mvn test" -Log b.log; cat b.log', 'mvn test; git diff',
              'bash -lc "cd web && mvn test"', 'python crafty.py gate -Cmd "cd web && mvn test"', "bash <<'EOF'\nmvn test\nEOF", 'cat > a <<-EOF\n\tx\n\tEOF\nmvn test', 'python kitbag.py lint; git diff --stat'):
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
                                                'D:/w/app/AGENTS.md', 'D:/w/app/a.java')] == [uc.TI, uc.WF, uc.KI, uc.CD, uc.PO, uc.CD]


def test_shell_output_is_classed_by_its_reader_and_split_by_kind(kit_env):
    """A read behind cd / export / VAR= in a chain is a code read, a filed log read a build log, the rest of 'other output' is named by kind, in the
    ledger item and the hover."""
    from bossy.lib import usage_context as uc
    cat = uc.context_cmd_cat
    for c in ('cd w; S=1a2b3c; git grep -n "total" $S -- web/src', 'export CLAUDE_AGENT=devy-1; cd ..; cat src/a.ts; sed -n 1,40p src/b.ts',
              'cd w && f() { grep -n x "$1"; }; f a.java', 'git -C a status; git -C a show HEAD:src/a.ts', 'for f in a b; do head -50 $f; done'):
        assert cat(c) == (uc.CD, 'shell reads'), c
    assert cat('cd w; make > m.log 2>&1; echo $?; tail -40 m.log') == (uc.BT, 'build log read')
    kinds = {'git -C a log --oneline -5; git -C b ls-files': 'git', 'cd w; python -X utf8 ranges.py src/a.ts | head -40': 'own script', "cd w; python - <<'E'\nprint(open('a').read())\nE": 'inline python',
             'export G=1; glab api projects/1/merge_requests': 'glab / gh', 'curl -s http://localhost:8080/health': 'web', 'mkdir -p out': 'other shell', 'git commit -m "fix; cat a.py"': 'git'}
    for c, k in kinds.items():
        assert cat(c) == (uc.OT, f'shell: {k}'), c
    for c in ('mkdir o; cat a.py 1> f', 'mkdir o; cat a.py &> f', 'mkdir o; cat a.py >| f'):
        assert cat(c) != (uc.CD, 'shell reads'), c
    src, log = ''.join(f'{i}\t    return total\n' for i in range(185, 215)), ''.join(f'12:00:{i:02d} started\n' for i in range(30))
    ranges = 'cd w; python -X utf8 src.py java service/A.java:185-215'   # a helper that prints source is a code read, another output stays
    assert [uc.context_chain_items(*uc.context_cmd_cat(ranges), '', t)[0][:2] for t in (src, log)] == [(uc.CD, 'shell reads'), (uc.OT, 'shell: own script')]
    cx = uc.new_context_rec('devy')
    for name, key, n in (('Bash', 'git -C a status', 300), ('WebFetch', 'http://x', 100)):
        c, item = uc.context_tool_cat(name, key)
        uc.add_context_tok(cx, c, n, '2026-12-05T10', 'result', item)
    uc.add_context_call(cx, 5000, '2026-12-05T10')
    whole = uc.context_whole(cx)
    tip = uc.context_tip(uc.context_cut(whole, cx['hours']))
    assert [uc.shown_item(i) for i in ('shell: glab / gh (image)', 'shell: reads')] == ['shell: GitLab / GitHub (image)', 'shell: reads']
    subs = lambda t: [x for x in t.split('\n') if x.startswith('↳ ')]   # sub-rows of 'other output + web', one a line
    assert subs(tip) == subs(uc.context_tip(uc.join_context([whole]))) == ['↳ new text by source · share · added', '↳ Git 75% · 543', '↳ web requests 25% · 181'], tip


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
    tip = usage.context_tip({**cx, 'n': 9, 'car': [1.3e9, 2.6e8, 1e8, 9.3e8, 0, 3.3e5, 3.8e8, 5e4, 1.5e8, 4e8, 1e8, -2e7], 'add': [3.2e7] * 4 + [0] + [3.2e7] * 7}).split('\n')
    lines = tip[tip.index('category · carried (re-sent each call) · added:') + 1:]
    assert lines[0].startswith('kit instructions 1.3B (') and lines[-1].startswith('unexplained 0 (0%)') and len(lines) == 11 and all(row.match(x) for x in lines), lines
    assert ' · kit 46% (instructions + scripts + work files) · ' in tip[0]
    sub = re.compile(js[js.index('SUB=/') + 5:js.index('$/;', js.index('SUB=/')) + 1])
    assert sub.match('↳ GitLab / GitHub 7% · 12k').groups() == ('GitLab / GitHub', '7%', '12k')
    note = re.compile(js[js.index('NOTE=/') + 6:js.index('$/i,', js.index('NOTE=/')) + 1], re.I)
    assert note.match('waste ignored: a, b · closed by /learny: see T 12').groups() == ('waste ignored', 'a, b · closed by /learny: see T 12')
    assert 'big?!NOTE.test(L[j])&&(m=SIZE.exec(L[j]))' in js   # a note ending in a number is no Largest results row
    tile = re.compile(js[js.index('TILE=/') + 6:js.index('$/,', js.index('TILE=/')) + 1])
    assert tile.match('start 1.3B').groups() == ('start ', '1.3B', None, '') and tile.match('total 1.2M tokens · ≥$3.50')
    assert [row.match(f'cost of all tokens {x}').group(2) for x in ('$12', '≥$12', 'no price')] == ['$12', '≥$12', 'no price']


def test_dashboard_rows_match_a_recount_of_the_transcripts(kit_env, tmp_path, monkeypatch):
    """Small fixed transcripts -> usage pass -> session history -> the Runs map: each day row's tokens, cost, calls, carried, context peak, time and
    hour cells equal a recount of the calls themselves, each call once and in the row its hour belongs to; the parts add up to the total."""
    from bossy.lib import session_history, supervise_resources as sr, usage, usage_context
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(tmp_path / 'tx'))
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    h0 = now.replace(minute=0, second=0)
    at = lambda h: h0 - datetime.timedelta(hours=h) + datetime.timedelta(minutes=5)
    price = {'claude-opus-5-6': (4, 20, 0.2), 'claude-sonnet-5-6': (2, 10, 0.1)}   # the official list, USD a million: input, output, cache read
    calls, tools = [], []   # [hour, model, input, output, cache read, minutes], [result at, minutes]

    def transcript(path, model, hours, tool=None, copy='', late=0):   # late: the last tool result lands that many hours on, in an hour without a model call
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(copy)
            put = lambda t, **o: fh.write(json.dumps({'type': o.pop('type'), 'timestamp': t.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z'), **o}, separators=(',', ':')) + '\n')
            for n, h in enumerate(hours):
                k = len(calls) + 1
                use = {'type': 'tool_use', 'id': f't{k}', 'name': 'Read', 'input': {'file_path': tool}}
                put(at(h), type='user', uuid=f'u{k}', message={'role': 'user', 'content': f'part {k}'})
                put(at(h) + datetime.timedelta(minutes=2), type='assistant', message={'role': 'assistant', 'id': f'msg_{k}', 'model': model, 'content': [use if tool else {'type': 'text', 'text': 'ok'}],
                    'usage': {'input_tokens': 100 * k, 'output_tokens': 1000 + k, 'cache_read_input_tokens': 20000 * k, 'cache_creation_input_tokens': 0}})
                w = 60 * late if h == hours[-1] else 0
                if tool:
                    tools.append([at(h) + datetime.timedelta(minutes=3 + w), 1 + w])
                    put(tools[-1][0], type='user', message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': f't{k}', 'content': 'x' * 4000}]})
                calls.append([at(h), model, 100 * k, 1000 + k, 20000 * k, 2])
        if 'agent-' in path.name:
            path.with_suffix('.meta.json').write_text(json.dumps({'agentType': 'devy', 'description': 'x', 'finished': True, 'spawnDepth': 2 if copy else 1}), encoding='utf-8')
    s1 = tmp_path / 'tx' / 's1'
    transcript(s1.with_suffix('.jsonl'), 'claude-opus-5-6', (74, 30, 26, 3, 1))   # the main session, over several days
    transcript(s1 / 'subagents' / 'agent-a1.jsonl', 'claude-sonnet-5-6', (28, 27, 5, 4), 'D:/w/.claude/.state/qa-runs/r/log.txt', late=1)   # on three board rows
    transcript(s1 / 'subagents' / 'agent-b1.jsonl', 'claude-new-9', (2,))   # a model without a price, on no board row
    transcript(s1 / 'subagents' / 'agent-c1.jsonl', 'claude-opus-5-6', (50, 49))   # an older day, on no board row
    transcript(s1 / 'subagents' / 'agent-0f.jsonl', 'claude-opus-5-6', (48,), copy=(s1 / 'subagents' / 'agent-c1.jsonl').read_text(encoding='utf-8'))   # its fork: opens with a copy of its messages
    transcript(s1 / 'subagents' / 'agent-e1.jsonl', 'claude-opus-5-6', (29, 6))   # an Agent-tool agent on the board under the workflow run's name
    transcript(s1 / 'subagents' / 'agent-g1.jsonl', 'claude-opus-5-6', (29,))   # on the board and waiting: no call in the last 24 h
    transcript(s1 / 'subagents' / 'agent-h1.jsonl', 'claude-sonnet-5-6', (24,), 'D:/w/x.txt', late=1)   # its only hour in the last 24 h: a tool result
    transcript(s1 / 'subagents' / 'agent-k1.jsonl', 'claude-opus-5-6', (24,))
    wd = s1 / 'subagents' / 'workflows' / 'wf_1'
    transcript(wd / 'agent-w1.jsonl', 'claude-sonnet-5-6', (29, 2, 1))   # a workflow step over two days
    (wd / 'journal.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in ({'type': 'started', 'agentId': 'w1', 'label': 'dev:x'}, {'type': 'started', 'agentId': 'w1', 'label': 'dev:x'}, {'type': 'result', 'agentId': 'w1', 'result': {'status': 'pass'}})), encoding='utf-8')
    for off in (0, 10 ** 9):   # read once, then all again with every file known (a new record version): a copied message counts once, with the agent that sent it
        cf = usage.paths.kit_path('usage-cache', create=True)
        usage.jsonio.write_atomic(cf, json.dumps({'files': {f: {**r, 'off': off} for f, r in ((usage.jsonio.read_json(cf) or {}).get('files') or {}).items()}}))
        usage.jsonio.write_atomic(cf.replace('.json', '.cold.json'), json.dumps({'files': {f: {**r, 'off': off} for f, r in ((usage.jsonio.read_json(cf.replace('.json', '.cold.json')) or {}).get('files') or {}).items()}}))
        u = usage.get_usage(now=now, seconds=60)
    bd = lambda n, run, state, f, a, b: {'name': f'{n} (devy)', 'run': run, 'state': state, 'tx': str(s1 / 'subagents' / f), 'started': at(a).isoformat(), 'last': at(b).isoformat(), 'ended': at(b).isoformat() if state == 'FINISHED' else None}
    board = [bd('devy-9', u['runs'][0]['run'], 'FINISHED', 'agent-e1.jsonl', 29, 6), bd('devy-8', 'r9', 'WAITING', 'agent-g1.jsonl', 29, 1),
             *(bd('devy-1', r, 'FINISHED', 'agent-a1.jsonl', a, b) for r, a, b in (('r1', 28, 27), ('r2', 5, 5), ('r3', 4, 4))), bd('devy-7', 'r4', 'FINISHED', 'agent-h1.jsonl', 24, 23)]
    got, rows, walls, cell = {}, [], [], usage.split_cell
    day = lambda tip: tip.split('\n')[0]
    monkeypatch.setattr(usage, 'split_cell', lambda o, kind, tip, *a, **k: ((got.setdefault(day(tip), o), rows.append((day(tip), o))) if kind == 'tc' else walls.append((o or {}).get('wall')), cell(o, kind, tip, *a, **k))[1])
    hist = lambda: session_history.history(now, dirs=[str(tmp_path / 'tx')], cache_file=str(tmp_path / 'hist.json'))
    shells = []
    draw = lambda hx=None, sec='runs': sr.format_supervise_html({'at': now.isoformat(), 'next': '', 'flags': [], 'agents': board, 'sessions': [], 'shells': shells, 'boardLive': [], 'stats': {'usage': u},
                                     'sessionHistory': hx or hist()}, parts=True, only=(sec,))['secs'][sec]   # noqa: E731
    row_of = lambda t: '24 h' if t >= h0 - datetime.timedelta(hours=23) else t.strftime('%a %d %b')   # the recount: the last 24 clock hours are one row, an older hour belongs to its calendar day
    days = {}
    for c in calls:
        days.setdefault(row_of(c[0]), []).append(c)
    assert len(days) >= 3
    faults = []
    for live in (False, True):   # the workflow run drawn ended, then live
        u['runs'][0].update({'status': 'running', 'state': 'running', 'wall': 10 ** 7} if live else {})
        if live:   # the Agent-tool agent under the run's name still works: one row, not a second one in the run
            board[0].update(state='ACTIVE', ended=None)
            board.append(bd('devy-6', u['runs'][0]['run'], 'ACTIVE', 'agent-k1.jsonl', 50, 1))   # its last call: the hour before the last 24; its row stays in the run
            shells.append({'pid': 4242, 'owner': 'devy-9', 'cmd': 'python long.py', 'state': 'running', 'age': 5})
        got.clear()
        rows.clear()
        walls.clear()
        page = draw()
        for name, cs in days.items():
            o = got.get(name) or got.get('Last 24 h' if name == '24 h' else name) or got.get('Today' if name == '24 h' else name) or {}
            cx = o.get('cx') or {}
            usd = lambda i: sum(c[2 + i] * price[c[1]][i] for c in cs if c[1] in price) / 1e6
            hours = {}
            for c in cs:
                hours[c[0].strftime('%Y-%m-%d %H')] = hours.get(c[0].strftime('%Y-%m-%d %H'), 0) + c[3]
            for what, shown, true in (
                    ('tokens', o.get('tok'), sum(sum(c[2:5]) for c in cs)), ('tokens by type', [o.get(k) for k in ('in', 'out', 'cr')], [sum(c[i] for c in cs) for i in (2, 3, 4)]),
                    ('cost', round(o.get('cost') or 0, 6), round(sum(usd(i) for i in range(3)), 6)), ('cost by type', [round(x, 6) for x in (o.get('cs') or [])[:3]], [round(usd(i), 6) for i in range(3)]),
                    ('tokens without a price', o.get('unp'), sum(sum(c[2:5]) for c in cs if c[1] not in price)), ('time', round(sum(o.get('tm') or []), 1), float(sum(c[5] for c in cs) + sum(m for t, m in tools if row_of(t) == name))),
                    ('calls', cx.get('n'), len(cs)), ('carried', round(sum(cx.get('car') or [])), sum(c[2] + c[4] for c in cs)), ('context peak', cx.get('pk'), max(c[2] + c[4] for c in cs)),
                    ('output per hour', {k: v[1] for k, v in (o.get('hrs') or {}).items() if v[1]}, hours)):
                if shown != true:
                    faults.append(f'{name} {what}: shown {shown}, true {true}')
            if o:
                tile = re.findall(r"<b class='kq [^']*kt'>([^<]*)<", cell(o, 'time', ''))
                if tile != [usage.split_num(sum(o.get('tm') or []), 'time')]:
                    faults.append(f"{name} time total: {tile} beside parts {o.get('tm')}")
        assert not faults, '\n'.join([f'live run: {live}'] + faults)
        assert 'kit work files' in page and 'no model call of devy-8 read in the last 24 h' in page   # the waiting agent keeps its row
        assert 10 ** 7 not in walls   # a live run's first to last time stays on no single day; a value no real row can have (a 50 h old agent is 3000 min at :05)
        assert page.count('>No usage record<') == page.count('no model call of devy-8 read in the last 24 h') + live and ('devy-6' in page) == live and [n for n, _ in rows].count('devy-9') == 0   # only the waiting agents have no record; devy-9's row is its own, not in the run
        mins = {n: o['min'] for n, o in rows if o and n.startswith('devy-1 · r')}
        assert mins['devy-1 · r2'] <= 60 and mins['devy-1 · r3'] <= 120, mins   # each board row: its own hours, not the transcript's
        assert sorted(o['wall'] for n, o in rows if o and n == 'wf_1' and o.get('wall') is not None)[:1] == [2], rows   # the run's older day: its 2 min there
        assert max(o['wall'] for n, o in rows if o and n == 'Workflows') <= 24 * 60
        assert not [n for n, o in rows if o and n != 'output 0' and not o['tok'] and 'no price' in usage.split_tip(o)]   # tool time only: no tokens, no cost ('output 0': a command's row, never priced)
        assert not re.search(r"aria-label='Own turns,(?:(?!aria-label=).)*>No usage record<", page, re.S)   # a day of agents only draws no own turns
    assert re.findall(r'transcript [^\']*agent-(\w+)\.jsonl', page[:page.index('PID 4242')])[-1] == 'e1' and 'devy-9 (devy): ACTIVE' in page   # its live shell and board state: on its own row
    assert re.search(r"devy-9 \(devy\): ACTIVE'><button[^>]*>x</button>.{0,80}>ACTIVE</span>", page) and re.search(r'Agent-tool agents this session started.{0,300}· 1 running', page)
    hid = hist()
    hid['sessions'] = [{**s, 'hidden': True} for s in hid['sessions']]
    assert 'devy-9 (devy): ACTIVE' in draw(hid)   # its session is not on the page: its row stays in the run
    chips = lambda page: [n for n, x in re.findall(r'<span class=gn0>([^<]*)</span>(.*?)</button>', page) if 'still reading' in x.lower()]
    assert u['unread']['hours'] == [] and not chips(draw()) and 'Still reading' not in draw() + draw(sec='trends')
    signs = lambda: (len(re.findall(r'≥(?:&lt;)?\$', draw(sec='trends'))), draw(sec='trends').count('≥'))
    full = signs()   # a model without a price has its own
    late = s1 / 'subagents' / 'agent-c1.jsonl'   # 70 KB more, not read when the pass ran out of time: its day is a lower bound on every panel
    with open(late, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({'type': 'user', 'pad': 'x' * 70000}) + '\n')
    os.utime(late, (at(49).timestamp() + 900,) * 2)
    old, left = {'v': 3, 'off': 9, 'days': {'2026-12-19|m': [1, 2, 3, 4, 0]}, 't0': at(50).isoformat(), 'cx': {'v': 1, 'off': 9}}, [40]   # an older version's record, 40 bytes of budget left: kept, and named unread
    assert usage.update_usage_file(str(late), old, left) is old and left == [0]
    behind = {'read': 0, 'size': 0, 'hours': set()}
    usage.add_unread(str(late), old, behind)
    assert behind['read'] == 0 and behind['hours'] == {at(50).strftime('%Y-%m-%d %H'), at(49).strftime('%Y-%m-%d %H')}
    rec = usage.update_usage_file(str(late), None, [10 ** 9])
    was = rec['cx'] = {'v': 1, 'off': 9}
    left = [40]
    assert usage.update_context_file(str(late), rec, left)['cx'] is was and left == [0]   # the context record too
    hours = lambda f, r, fresh=False: (b := {'read': 0, 'size': 0, 'hours': set()}, usage.add_unread(str(f), r, b, fresh))[0]['hours']   # noqa: E731
    small, key = tmp_path / 'agent-new.jsonl', lambda h: at(h).strftime('%Y-%m-%d %H')
    small.write_text(json.dumps({'type': 'user', 'timestamp': at(60).isoformat()}, separators=(',', ':')) + '\n', encoding='utf-8')
    size = small.stat().st_size
    read = {'v': 5, 'off': size, 't0': at(60).isoformat(), 't1': at(3).isoformat(), 'cx': {'v': usage_context.CTX_V, 'off': size, 'hours': {key(4): []}}}
    assert min(hours(small, {})) == key(60)   # small and never read: from its first line, not its file's birth
    assert not hours(small, read) and min(hours(small, {**read, 'cx': {**read['cx'], 'off': 5}})) == key(4)   # only the context behind: from its last hour
    with open(small, 'a', encoding='utf-8') as fh:
        fh.write('x' * 70000)
    assert not hours(small, read)   # a last line that was never finished
    with open(small, 'a', encoding='utf-8') as fh:
        fh.write('\n')
    assert min(hours(small, read)) == key(3)
    only = tmp_path / 'agent-only.jsonl'
    only.write_text('x' * 1100000, encoding='utf-8')
    assert not hours(only, {}, True) and hours(only, {})   # an unfinished only line: dropped once read to its end, marked when the pass had no time
    took = []
    monkeypatch.setattr(usage.params, 'add_elapsed', lambda k, *a, **kw: took.append(k))
    whole, u = u, usage.get_usage(now=now, seconds=0)
    assert not took   # a pass cut at its cap is no proof the cap is short: it goes on next time
    assert u['partial'] and u['unread']['hours'] == [at(49).strftime('%Y-%m-%d %H')] and chips(draw()) == [row_of(at(49))]
    assert all('GB of transcripts read' in p and at(49).strftime('%a %d %b') in p for p in (draw(), draw(sec='trends'))) and all(a > b for a, b in zip(signs(), full))
    assert re.search(r'Usage(?:\n|&#10;)output tokens ≥', draw(sec='trends')) and re.search(r"'output tokens ≥\S+ in 7 d, all kinds ≥", draw(sec='trends'))   # the cells, the row's hover
    assert usage.usage_since(u, at(24))['unread']['hours'] == []   # a stats reset clears that day: nothing of it is waited for
    inside = [usage.usage_since({'days': [{'day': at(24 * n).strftime('%Y-%m-%d')}]}, at(24)).get('cutInside') for n in (3, 0)]
    assert inside == [True, False]   # the sums per role also hold days from before the reset: the page says so
    step = usage_context.update_context_file

    def grown(path, rec, left):   # a live session writes on while the pass reads
        rec = step(path, rec, left)
        if path == str(late):
            with open(late, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'type': 'user', 'pad': 'x' * grow}) + '\n')
        return rec
    monkeypatch.setattr(usage_context, 'update_context_file', grown)
    for grow, seconds, marked in ((700, 60, False), (0, 0, True), (70000, 60, True)):   # grown a little since its read; the same lines when the pass has no time; grown a lot
        assert bool(usage.get_usage(now=now, seconds=seconds)['unread']['hours']) == marked, (grow, seconds)
    monkeypatch.setattr(usage_context, 'update_context_file', step)
    u = whole
    for x in u['agentSteps']:   # a record without its hours (read before they were kept): whole, on the day it ended
        x['hrs'] = None
    assert 'Runs view failed' not in draw()


def test_merged_mrs_count_past_the_first_page(kit_env, monkeypatch):
    """130 MRs merged in the week: the host lists 100 a page; a host that repeats its page ends the list."""
    from _kit import host
    from bossy.lib import usage
    now = datetime.datetime.now().astimezone()
    mr = lambda i: {'iid': i, 'merged_at': now.isoformat(), 'created_at': now.isoformat(), 'author': {'username': 'me'}, 'source_branch': f'f/{i}', 'target_branch': 'main'}
    every = [mr(i) for i in range(1, 131)]
    monkeypatch.setattr(usage, 'config', type('C', (), {'conf': staticmethod(lambda: type('K', (), {'tracker_repos': ['web']})())}))
    monkeypatch.setattr(host, 'host_user', lambda: 'me')
    monkeypatch.setattr(host, 'host_project', lambda r, raw=False: r)
    monkeypatch.setattr(host, 'deploy_mr', lambda *a: False)
    for answer, n in ((lambda pg: every[100 * (pg - 1):100 * pg], 130), (lambda pg: every[:100], 100)):
        monkeypatch.setattr(host, 'invoke', lambda verb, a, answer=answer: answer(a['page']))
        got = usage.usage_host_mrs(now - datetime.timedelta(days=6), now, None)
        assert len(got['mrs']) == n
    monkeypatch.setattr(host, 'invoke', lambda verb, a: every[:100] if a['page'] == 1 else None)   # page 2 not read: the last whole count stays
    prev = {**got, 'at': (now - datetime.timedelta(days=1)).isoformat()}
    monkeypatch.setattr(usage.leases, 'beat_minutes', lambda: 5)
    assert usage.usage_host_mrs(now - datetime.timedelta(days=6), now, prev) is prev and usage.usage_host_mrs(now - datetime.timedelta(days=6), now, None) is None


def test_a_model_without_a_price_is_never_zero_dollars(kit_env):
    """Unknown cost: 'no price', a lower bound beside priced tokens; the ledger's rows too. Both models in use have the official price."""
    from bossy.lib import usage, usage_context as uc
    assert usage.usage_cost_split([10 ** 6, 10 ** 6, 10 ** 6, 10 ** 6, 0], 'claude-opus-5-6') == [4, 20, 0.2, 5] and usage.usage_cost_split([10 ** 6, 10 ** 6, 10 ** 6, 10 ** 6, 0], 'claude-sonnet-5-6') == [2, 10, 0.1, 2.5]
    o = {'tok': 400, 'in': 100, 'out': 100, 'cr': 100, 'cw': 100, 'cost': None, 'cs': None, 'unp': 400, 'unpM': 'claude-new-9'}
    for x in (o, {**o, 'cost': 0.0, 'cs': [0.0] * 4}):
        assert '$0' not in usage.split_cell(x, 'tc', usage.split_tip(x)) and 'no price' in usage.split_tip(x)
    assert 'cache write 0 · $0.00' in usage.split_tip({**o, 'cw': 0, 'cost': 1.0, 'cs': [0.5, 0.25, 0.25, 0], 'unp': 100})   # no tokens of a kind: they cost nothing
    assert re.search(r'k-cw k4[^>]*>0<small>\$0\.00', usage.split_cell({**o, 'cw': 0, 'cost': 1.0, 'cs': [0.5, 0.25, 0.25, 0], 'unp': 100}, 'tc', ''))
    assert '≥$1.00' in usage.split_tip({**o, 'cost': 1.0, 'cs': [0.25] * 4, 'unp': 100})
    assert [uc.priced(v, unp, 10, f'${v}') for v, unp in ((0, 10), (3, 4), (3, 0))] == ['no price', '≥$3', '$3']


def test_context_waste_and_ledger_say_what_they_count(kit_env, tmp_path, monkeypatch, capsys):
    """'273 x 18,097' is 273 tokens an item, loaded 18,097 times; waste sizes are bytes / 4; kit work files are their own row in the Kit total."""
    from bossy.lib import usage_context as uc
    tx = tmp_path / 's' / 'subagents'
    tx.mkdir(parents=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    ts = now.strftime('%Y-%m-%dT%H:%M:%S.000Z')
    rows = [{'type': 'assistant', 'message': {'id': 'm1', 'model': 'claude-new-9', 'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'file_path': 'D:/w/.claude/.state/x.json'}}], 'usage': {'input_tokens': 900, 'output_tokens': 9}}},
            {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'y' * 8000}]}},
            {'type': 'assistant', 'message': {'id': 'm2', 'model': 'claude-new-9', 'content': [], 'usage': {'input_tokens': 4000, 'output_tokens': 9}}}]
    (tx / 'agent-l1.jsonl').write_text(''.join(json.dumps({'timestamp': ts, **r}, separators=(',', ':')) + '\n' for r in rows), encoding='utf-8')
    monkeypatch.setenv('KIT_TRANSCRIPTS', str(tmp_path))
    uc.show_ledger(now - datetime.timedelta(hours=1), now + datetime.timedelta(hours=1))
    out = capsys.readouterr().out
    assert 'no price for claude-new-9' in out and '$0' not in out and 'kit work files' in out and re.search(r'[\d,]+ tokens x 1 loads', out), out
    led = json.loads(open(re.search(r'every item: (.+)', out).group(1).strip(), encoding='utf-8').read())
    assert all(x['costUsd'] is None for x in [*led['byRole'].values(), *led['items'], *led['rows']]), led
    ko, wf, tot = (float(re.search(rf'{n} +([\d.]+)%', out).group(1)) for n in ('kit script output', 'kit work files', r'kit total \(first 3 kinds\)'))
    assert ko == 0 and wf > 30 and tot >= wf
    cx = {**uc.new_context_rec(), 'n': 9, 's0': 10, 'pk': 10, 'pks': 10, 'sum': 90, 'agents': 1, 'w': [0, 17000, 10, 90000, 0, 0], 'rr': [7, 'needed.txt'], 'top': ['9000|1|x']}
    tip = uc.context_tip(cx)
    assert 'most: needed.txt 7x' in tip and '(90k est. tokens together)' in tip and '\nwaste: ' in tip and 'est. tokens (bytes / 4):' in tip, tip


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


def test_a_kit_handoff_closes_on_its_record_not_on_a_missing_branch(kit_env, monkeypatch):
    from bossy.lib import board, units
    ho = {'agent': 'kitty-1', 'type': 'kitty', 'run': 'no-such-run', 'session': 's1', 'beat': '2026-12-11T05:00:00Z', 'worktrees': ['D:/nowhere/x']}
    assert board.handoff_done(ho, [ho], {}) == ''
    monkeypatch.setattr(units, 'landed', lambda b: True)
    assert board.handoff_done(ho, [ho], {}) == 'kit/no-such-run landed'


def test_a_refused_join_says_why_in_the_call_log(kit_env, capsys):
    from _kit import log
    from bossy.lib import board
    log.CALL.pop('why', None)
    assert board.board('join') == 2
    assert log.CALL.pop('why', '').startswith('usage: bossy.py board join')
    assert board.board('beat', session='none-1') == 3 and 'unknown session' in log.CALL.pop('why', '')
    assert board.board('leave', status='stopped') == 2 and log.CALL.pop('why', '').startswith('usage: board leave')
    assert board.board('leave', run='r1', status='stopped') == 1 and 'no stop covers' in log.CALL.pop('why', '')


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
def test_a_step_starts_at_its_own_prompt(tmp_path):
    """Its first line carries the start of the whole workflow: a step that waited for a slot looked as long as the run."""
    from bossy.lib import usage
    f = tmp_path / 'agent-1.jsonl'
    ln = lambda kind, m, **x: json.dumps({'type': kind, 'timestamp': f'2026-12-20T10:{m:02d}:00Z', **x}, separators=(',', ':')) + '\n'   # noqa: E731
    said = {'message': {'id': 'm1', 'model': 'claude-m', 'usage': {'input_tokens': 5, 'output_tokens': 1}}}
    f.write_text(ln('attachment', 0) + ln('user', 40) + ln('assistant', 41, **said) + ln('user', 45), encoding='utf-8')
    rec = usage.update_usage_file(str(f), None, [10 ** 6])
    assert (rec['t0'], rec['t1']) == ('2026-12-20T10:40:00Z', '2026-12-20T10:45:00Z')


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
    d = txt / 's1' / 'subagents'   # started directly, and one that only read the words
    (d / 'agent-d1.jsonl').write_bytes(f.read_bytes())
    (d / 'agent-d2.jsonl').write_text(jl({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': "'apiError': 'usage_limit_reached' You've hit your daily limit"}]}}), encoding='utf-8')
    from bossy.lib import usage
    got = usage.usage_limits()
    assert len(got) == 1 and got[0]['runs'] == ['wf_ul1', 'wf_ul2', 'agent-d1'], got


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
