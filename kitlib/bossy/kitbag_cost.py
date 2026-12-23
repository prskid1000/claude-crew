"""kitbag_cost.py (plugin): start tokens per agent type and each workflow run's prompts (kitty step 8 after a workflow change).

  python -X utf8 kitlib/bossy/kitbag.py cost [<kit>] [--steps] [--all] [--json] | --waits   # --all: every row; --waits: wait turns a day

kitbag.py loads it and shares its own names (run, load, manifest, start_rows, frontmatter).
Sections: L12-88 cost
Exit codes: 0 ok · 2 usage error.
"""
import json, shutil, sys
import os.path as osp

# ---- cost: start tokens per agent type + workflow prompts (kitty step 8 after a workflow change)
# Runs every workflow under node with mock agents (one canned result per step label) and records each prompt's size.
COST_MJS = osp.join(osp.dirname(osp.abspath(__file__)), 'kitbag_cost.mjs')   # ref-ok: a node ES module that renders the workflows

def workflow_calls(kit):
    """Every agent() call of the sample workflow runs: {wf, label, agentType, model, effort, tokens}; [] without node."""
    node = shutil.which('node')
    if not node:
        return []
    from pokey.lib.results import RESULTS
    shown = osp.abspath(main_clone(kit))   # a worktree's prompts carry the live clone's path, as runs do (the start rows: wt_org_descs)
    rc, o, e = run([node, COST_MJS, kit, json.dumps(list(RESULTS)), shown], timeout=kit_param('audit.stepTimeoutSec'), param='audit.stepTimeoutSec')
    try:
        calls = json.loads(o).get('calls', [])
    except ValueError:
        print(f'kitbag cost: the workflow render failed (exit {rc}): {(e or o)[:300]}', file=sys.stderr)
        return []
    for c in calls:
        c['tokens'] = (c['bytes'] + 3) // 4
    return calls

def preload_tokens(k):
    """{agent: tokens of the skills its frontmatter `skills:` preloads}: a workflow step agent loads them whole."""
    out = {}
    for agent in manifest(k.dir).get('agents') or {}:
        sk = (frontmatter(k.texts.get(f'agents/{agent}.md', '')).get('skills') or '').split(',')
        out[agent] = sum((len((read(osp.join(k.dir, f'skills/{s.strip()}/SKILL.md')) or '').encode('utf-8')) + 3) // 4 for s in sk if s.strip())
    return out

def cmd_cost(a):
    """Start tokens (UTF-8 bytes / 4) per agent type (always-loaded files, agent definition, its skill, its step-0 notes)
    plus each workflow run's prompts and each step's always-loaded files and preloaded skills."""
    flags, rest = parse_opts(a)
    if '--waits' in flags:   # the daily wait metric (owner 2026-12-22): turns spent on a Monitor, a sleep or an until-loop, from the usage cache
        from bossy.lib.usage import wait_days
        rows = wait_days()
        print('| Day | wait turns | cache-read tokens |\n|---|---:|---:|\n' + '\n'.join(f'| {d} | {n} | {cr} |' for d, n, cr in rows) if rows
              else 'no wait turns in the usage cache (bossy.py usage refreshes it)')
        return 0
    kit = osp.abspath(rest[0] if rest else KIT_DIR)
    calls = workflow_calls(kit)
    wfs = {wf: [c for c in calls if c['wf'] == wf] for wf in sorted({c['wf'] for c in calls})}
    if '--steps' in flags:
        rep = Report('cost-steps', kit, '--all' in flags)
        for c in calls:
            rep.keep(f"{c['wf']:15} {c['label']:18} {c['agentType']:12} {c['model']:7} {c['effort']:6} {c['tokens']:6}")
        for wf, cs in wfs.items():
            top = sorted({c['label']: c['tokens'] for c in cs}.items(), key=lambda x: -x[1])[:3]
            rep.say(f"{wf}: {len(cs)} steps, {sum(c['tokens'] for c in cs)} prompt tokens; largest {', '.join(f'{n} {t}' for n, t in top)}")
        rep.end()
        return 0
    k = load(kit)
    starts = start_rows(k)   # the same numbers as lint START-BUDGET
    always = max((al for _, al, _ in starts), default=0)
    pre = preload_tokens(k)
    by_agent = {agent: al + pre.get(agent, 0) for agent, al, _ in starts}   # an omitClaudeMd agent (steppy) loads less
    rows = [{'agent': f'{agent} (start)', 'always': al, 'files': own} for agent, al, own in starts]
    for wf, cs in wfs.items():
        rows.append({'agent': f'run: {wf} ({len(cs)} steps)', 'always': sum(by_agent.get(c['agentType'], always) for c in cs), 'files': sum(c['tokens'] for c in cs)})
    for row in rows:
        row['total'] = row['always'] + row['files']
    if '--json' in flags:
        print(json.dumps(rows, indent=1))
        return 0
    rep, n = Report('cost', kit, '--all' in flags), len(starts)
    rep.keep('| Agent / run | always-loaded | start files / prompts | total |\n|---|---:|---:|---:|')
    for row in rows:
        rep.keep(f"| {row['agent']} | {row['always']} | {row['files']} | {row['total']} |")
    if not rep.every:   # the same totals, one line per kind
        rep.say(f"start tokens (always-loaded {always}): " + ', '.join(f"{r['agent'].split()[0]} {r['total']}" for r in rows[:n]))
        if rows[n:]:
            rep.say('run tokens (start + prompts): ' + ', '.join(f"{r['agent'][5:].split(' (')[0]} {r['total']}" for r in rows[n:]))
    rep.end()
    return 0

COMMANDS = {'cost': cmd_cost}
ARGS = {'cost': ({'--steps', '--json', '--waits', '--all'}, set(), True)}
