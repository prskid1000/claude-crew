# devtools_selftest.py: devtools.py selftest's helpers (process gates, publish rounds, report adapters).
# Usage: devtools.py runs it in its own namespace (_part('selftest')): devtools' names are its names; never imported or run alone.
# The verb: python -X utf8 devtools.py selftest. Exit codes: none (devtools.py's).
# Sections: L6-566 selftest · L569-1244 selftest helpers

# ---- selftest: offline checks
def selftest():
    """Offline checks (missing body file refused; mergeAfter finds producers, warns on an unmatched repo name; merge_word).
    Exit 0 = all pass."""
    import contextlib as _c, io
    fails = 0
    CFG.pop('holdMerge', None); CFG.pop('steps', None)
    from _kit.config import effective as _eff   # process_gates reads the cached effective config: same object, cleaned in place
    for lay in (CFG, _eff()):
        lay.pop('process', None); lay.pop('naming', None)
        if isinstance(lay.get('docs'), dict): lay['docs'] = {k: v for k, v in lay['docs'].items() if k != 'testingDocs'}
    globals().update(TRACKER_TYPE='none', TAG='')   # a person's tracker.type never steers the selftest (cases set their own)
    os.environ['KIT_ORG_DIR'] = os.path.join(KIT_DIR, '.runtime', 'selftest-no-org')   # nor an org lock (_kit.steps reads it for a passed config)
    import kitbag as _kb   # the person's org / personal layers never steer the selftest's gates (a personal LOOP off failed 4 cases; docs.testingDocs / process 24)
    globals()['step'] = lambda k, conf=None, kind=None, repos=(), run=None: _kb.step_resolve(
        k, _kb.steps_registry(), CFG if conf is None else conf, {'kind': kind, 'repos': list(repos or []), 'run': run})['value']

    def expect(what, cond):
        nonlocal fails
        print(('PASS ' if cond else 'FAIL ') + what)
        fails += 0 if cond else 1

    def refused(what, fn, text):
        try:
            fn(); expect(what, False)
        except SystemExit as e:
            expect(what, text in str(e))
    g0 = globals()   # the legacy steps.policy.gates / mr.footer rows; neutral checks below
    LEGACY_GATES = {'promote': 'builtin:testingDocs', 'merge': 'builtin:testingDocs', 'finish': 'builtin:testingDocs', 'mrBody': 'builtin:testingDocs', 'bugFix': 'builtin:reproRow'}
    CFG['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}; g0['FOOTER'] = '\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)'
    refused('a missing body file is refused', lambda: _body('no-such-body.md'), 'file not found')
    expect('multi-line body text passes', _body('a\nb') == 'a\nb')
    refused('merge: a repo name instead of a worktree folder is refused', lambda: remote('no-such-checkout-x1'), 'not a folder')
    page = md_to_html('![shot 1](https://x/a.png "260") [link](https://y)\n![b](c.png)')
    expect('md_to_html: images with width (default 600) and captions, links stay links', '<img src="https://x/a.png" width="260"><br><i>shot 1</i>' in page
           and '<img src="c.png" width="600">' in page and '<a href="https://y" target="_blank" rel="noopener">link</a>' in page)
    spec_only = ['svc/api/cypress/**', 'svc/api/package.json']   # incident 2026-11-14: a spec-only area's MR changed product files
    diff = ['svc/api/cypress/e2e/inv.cy.js', 'svc/api/package.json', 'svc/api/src/main/java/InventoryService.java', 'svc/api/cypress.config.js']
    expect('scope: files outside the area globs are named (** any depth, an exact file, a sibling is outside)',
           scope_outside(diff, spec_only) == diff[2:] and scope_outside(diff, []) == [] and scope_outside(['a/b/c.ts'], ['a/']) == []
           and scope_outside(['a/x.ts', 'a/b/x.ts'], ['a/*.ts']) == ['a/b/x.ts'] and scope_outside(['x/test/y.ts', 'test/z.ts'], ['**/test/**']) == []
           and scope_outside(['s/a.ts', 's/b/c.html', 's/d.css', 'S/a.ts'], ['s/**/*.{ts,html}']) == ['s/d.css', 'S/a.ts'])   # {a,b}, case kept
    expect('scope: {a, b} with a space matches; merge --scope widens the STEP\'s area, never narrows it',
           scope_outside(['p/b/x', 'p/c/x'], ['p/{a, b}/*']) == ['p/c/x'] and merge_scope('ai/**', ['db/**', 'ai/**']) == ['ai/**', 'db/**']
           and merge_scope('', ['db/**']) == ['db/**'])
    no = scope_refusal(diff, spec_only, 'f/t1-specs', what='merge')
    expect('scope: the refusal names the files, the area and the decision path', 'merge refused: 2 file(s)' in no and 'InventoryService.java' in no
           and '-Gate scope -Item f/t1-specs' in no and scope_refusal(diff[:2], spec_only, 'b') == '')
    td = tempfile.mkdtemp(); lg = os.path.join(td, 'scopes.jsonl')
    with open(lg, 'w', encoding='utf-8') as fh:
        fh.write(''.join(json.dumps({'event': 'area', 'mr': 'api!5', 'globs': g}) + '\n' for g in (['old/**'], spec_only)) + '{"event": "area", "mr": "api!55", "globs": ["x"]}\n{"event": "area", "mr": "api!5", "glo\n')
    expect('scope: a deferred merge (no record, no --scope) takes the MR\'s last logged area, a torn line skipped', scope_of(td, '', 'api!5', lg) == spec_only
           and scope_of(td, '', 'api!6', lg) == [] and scope_of(td, 'a/**, b/', 'api!5', lg) == ['a/**', 'b/'])
    for c in (['init', '-q', '-b', 'f/area-m'], ['-c', 'user.name=t', '-c', 'user.email=t@e', 'commit', '-q', '--allow-empty', '-m', 'x']):
        subprocess.run(['git', '-C', td, *c], capture_output=True)
    with open(os.path.join(td, '.git', 'claude-scope'), 'w', encoding='utf-8') as fh:
        fh.write('web/site/**\n')   # incident 2026-11-21: a re-leased slot refused another branch's MR
    expect('scope: merge reads the worktree record only when the slot is on the MR\'s branch, else the MR\'s logged area',
           scope_of(td, '', 'api!5', lg, branch='f/area-m') == ['web/site/**'] and scope_of(td, '', 'api!5', lg, branch='fix/other') == spec_only
           and scope_of(td, '', 'api!6', lg, branch='fix/other') == [])
    shutil.rmtree(td, ignore_errors=True)
    wb = {'name': 'w', 'today': 'specs live in specs/', 'mandate': ['m'], 'agents': [{'id': 'W2c', 'items': 'A1', 'area': 'specs', 'paths': spec_only}]}
    expect('wave brief: an area\'s paths are in the brief and the /buildy args', 'svc/api/cypress/**' in render_wave_brief(wb)
           and json.loads(wave_files(wb, 'b.md')['b.args.json'])['agents'][0]['paths'] == spec_only)
    wm = {**wb, 'agents': [{**wb['agents'][0], 'migrationRange': '20261203640000-099'}]}
    expect('wave brief: an area\'s migrationRange reaches the /buildy args as migrations (datay review)',
           json.loads(wave_files(wm, 'b.md')['b.args.json'])['agents'][0].get('migrations') == '20261203640000-099' and 'migrationRange' not in json.loads(wave_files(wm, 'b.md')['b.args.json'])['agents'][0])
    w2 = {**wb, 'agents': [{**wb['agents'][0], 'id': 'a1', 'startAfter': 'migration 0640 merged'}, {**wb['agents'][0], 'id': 'a2', 'startAfter': ['a1']}]}
    sa_ags = json.loads(wave_files(w2, 'b.md')['b.args.json'])['agents']
    expect('wave brief: startAfter (no buildy key) -> dependsOn for an area id, else the note; never a refused args key',
           sa_ags[1].get('dependsOn') == ['a1'] and 'start after: migration 0640 merged' in sa_ags[0].get('note', '') and not any('startAfter' in a for a in sa_ags))
    bad_mode = ''
    try:
        wave_mode('hotfix')
    except ValueError as x:
        bad_mode = str(x)
    expect('wave brief: mode fix -> bugfix, build -> feature, none -> feature, an unknown one refused',
           json.loads(wave_files({**wb, 'mode': 'fix'}, 'b.md')['b.args.json'])['mode'] == 'bugfix' and wave_mode('build') == 'feature'
           and wave_mode(None) == 'feature' and 'not a /buildy mode' in bad_mode)
    expect('wave brief: the MR title and body limits from "Writing standards" (retro 2026-11-22)', ' '.join(f'; {prose_limits("mr-body") or "mr-body"}'.split()) in ' '.join(render_wave_brief(wb).split())
           and (not os.path.exists(os.path.join(KIT_DIR, 'skills/crafty/references/templates.md')) or ' limits ' in prose_limits('mr-body')))   # a test kit may lack templates.md
    td = tempfile.mkdtemp(); wsp, wbp = os.path.join(td, 'w.json'), os.path.join(td, 'wave-x.md')
    with open(wsp, 'w', encoding='utf-8') as fh:
        json.dump(wb, fh)
    with contextlib.redirect_stdout(io.StringIO()):
        render_cmd(['wave-brief', wsp, wbp])
    expect('wave brief: names the contracts file it writes (<brief stem>.contracts.md)', '`wave-x.contracts.md`' in open(wbp, encoding='utf-8').read() and os.path.isfile(os.path.join(td, 'wave-x.contracts.md')))
    with open(wbp, encoding='utf-8') as fh:
        wb_txt = re.sub(r'(?m)^(#+ Findings \(rechy\)[^\n]*\n)', r'\1- F1 spike says yes\n', fh.read(), count=1)
    with open(wbp, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(wb_txt)
    with contextlib.redirect_stdout(io.StringIO()):
        render_cmd(['wave-brief', wsp, wbp])
    expect('wave brief: a re-render keeps the Findings (rechy) section; args.brief is absolute (tidy-27)', '- F1 spike says yes' in open(wbp, encoding='utf-8').read()
           and os.path.isabs(json.loads(wave_files(wb, 'b.md')['b.args.json'])['brief']))
    shutil.rmtree(td, ignore_errors=True)
    # order (owner 2026-11-23): dependsOn + producers -> waves
    wo = {'name': 'v2', 'agents': [{'id': 'A', 'task': 't1'}, {'id': 'B', 'task': 't2', 'dependsOn': ['A']}, {'id': 'C', 'task': 't3'}, {'id': 'D', 'task': 't4'}, {'id': 'E', 'task': 't4'}],
          'contracts': [{'producer': 'B', 'consumers': 'C, D'}]}
    ot = order_tasks(wo); cy = wave_order({'agents': [{'id': 'X', 'dependsOn': ['Y']}, {'id': 'Y', 'dependsOn': ['X']}, {'id': 'Z'}]})[0]
    expect('wave order: A, B (dependsOn), C (consumer); D / E share t4 (skipped); labels "<name> wave <n>" (naming: wave-<n>); a cycle: own row',
           wave_order(wo)[0] == [(1, ['A', 'E']), (2, ['B']), (3, ['C', 'D'])] and [(t['task'], t['wave'], t['waitsOn']) for t in ot['tasks']] == [('t1', 'v2 wave 1', []), ('t2', 'v2 wave 2', ['t1']), ('t3', 'v2 wave 3', ['t2'])]
           and cy == [(1, ['Z']), ('cycle', ['X', 'Y'])] and '| 2 | B | t2 | A |' in render_wave_brief(wo) and 'b.order.json' in wave_files({**wo, 'mandate': ['m']}, 'b.md'))
    agent_env = {n: os.environ.pop(n, None) for n in ('CLAUDE_AGENT', 'KIT_AGENT')}
    try:
        own_spec({'by': 'AA', 'checks': [{'id': 'S2', 'by': 'BB'}]}, {'checks': [{'id': 'S3'}]})
        anon = ''
    except SystemExit as e:
        anon = str(e)
    finally:
        os.environ.update({n: v for n, v in agent_env.items() if v})
    expect('cases add: no CLAUDE_AGENT on a spec holding agents\' rows is refused', 'holds rows of AA, BB: set CLAUDE_AGENT' in anon)
    oa_real, agent_env = globals()['owner_active'], {n: os.environ.get(n) for n in ('CLAUDE_AGENT', 'KIT_AGENT')}
    globals()['owner_active'], os.environ['CLAUDE_AGENT'] = (lambda a: a == 'BB'), 'CC'
    own_old = {'by': 'AA', 'title': 'AA title', 'checks': [{'id': 'S2', 'by': 'BB'}, {'id': 'S4', 'by': 'DD'}]}
    def own_try(new, rep):
        try:
            with _c.redirect_stderr(io.StringIO()):
                own_spec(own_old, new, rep)
            return new
        except SystemExit as e:
            return str(e)
    try:
        own_gone, own_plain, own_live = own_try({'checks': [{'id': 'S4'}], 'title': 'CC title'}, True), own_try({'checks': [{'id': 'S4'}]}, False), own_try({'checks': [{'id': 'S2'}]}, True)
    finally:
        globals()['owner_active'] = oa_real
        for n, v in agent_env.items():
            os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
    expect('cases add --replace: a row of an agent that left the board is taken over (by = caller), the first adder\'s title kept; without --replace, or a live owner\'s row, refused',
           isinstance(own_gone, dict) and own_gone['checks'][0]['by'] == 'CC' and 'title' not in own_gone and 'S4 (DD)' in str(own_plain) and 'S2 (BB)' in str(own_live))
    fc = {'checks': [{'id': 'T1'}], 'qualities': [{'id': 'Q1'}], 'cases': [{'id': 'A1', 'check': 'T1', 'result': 'NOT_TESTED_LOCAL'}, {'id': 'A2', 'steps': 'open Help', 'expected': 'Help shows', 'result': 'NOT_TESTED_LOCAL: stub'},
                                              {'id': 'A3', 'result': 'PASS'}, {'id': 'A4', 'check': 'Q1', 'result': 'NOT_TESTED_LOCAL'}, {'id': 'A5', 'steps': 'POST /api/x', 'result': 'NOT_TESTED_LOCAL'}]}
    expect('finish: an uncarried NOT_TESTED_LOCAL case gets a human check (free T id, its steps, API case noUi); carried or PASS: none',
           cases_fill_checks(fc) == ['A2 -> T3', 'A5 -> T4'] and fc['cases'][1]['check'] == 'T3' and fc['checks'][1]['steps'] == 'open Help' and fc['checks'][2].get('noUi')
           and not [g for g in cases_gaps(fc) if g.startswith('check ')] and not cases_fill_checks(fc))
    ng, nv = globals(), {}
    nd = tempfile.mkdtemp()
    nf = os.path.join(nd, 'T9-ai.md')
    open(nf, 'w', encoding='utf-8').write('new round')
    for n_, f_ in (('state_read', lambda f: {'cases': {'checks': [1]}}), ('task_file', lambda k: os.path.join(nd, 'none.json')), ('cases_file', lambda t, k: nf),
                   ('docs', lambda: [{'key': 'testing-ai'}]), ('kit_path', lambda n, **k: nd),
                   ('_pub_read', lambda k: {'url': 'https://d/1', 'rounds': [{'body': 'old round', 'seq': 1, 'src': os.path.normcase(os.path.abspath(nf))}]})):
        nv[n_], ng[n_] = ng.get(n_), f_
    try:
        newest = (_newest_doc('T9', 'testing-ai', 'ai', 'https://d/1'), _newest_doc('T9', 'testing-ai', 'ai', 'https://d/other'), _newest_doc('T9', 'testing-ai', 'ai', None))
        ng['_pub_read'] = lambda k: {'url': 'https://d/1', 'rounds': [{'body': 'hand written', 'seq': 1, 'src': 'x.md'}]}
        hand = _newest_doc('T9', 'testing-ai', 'ai', 'https://d/1')
    finally:
        ng.update(nv); shutil.rmtree(nd, ignore_errors=True)
    expect('finish: the task\'s own published doc by URL while its cases spec renders another text -> the rendered file (newest round); another URL, none or a hand-written round: as given',
           newest == (nf, 'https://d/other', None) and hand == 'https://d/1')
    with _c.redirect_stdout(io.StringIO()) as hp:
        hrc = spec_cmd(['write', 'T1', 'nofile.json', '--help'])   # usage, exit 0, nothing published
    expect('spec write ... --help: usage and exit 0 before anything is written', hrc == 0 and 'spec write' in hp.getvalue())
    with _c.redirect_stdout(io.StringIO()) as hp2:
        hrc2 = spec_cmd(['setup', '--help'])   # usage too: mmdc is not installed
    expect('spec setup --help: that verb\'s usage and exit 0, no install', hrc2 == 0 and 'spec setup' in hp2.getvalue() and 'spec write' not in hp2.getvalue())
    expect('spec template bug: every section names the JSON key spec write takes', all(f'key: {f}' in spec_template(['bug']) for f, *_ in spec_sections('bug')))
    sg, sv = globals(), {}
    for n_, f_ in (('spec_rec', lambda k: {'data': {'rules': [{'id': 'S1', 'text': 'one'}, {'id': 'S2', 'text': 'two'}, {'id': 'S3', 'status': 'removed'}]}}),
                   ('spec_wanted', lambda k: (['S1'] if k == 'T1' else ['S1', 'S2'] if k == 'T3' else ['S2'], {})), ('spec_decision_gaps', lambda k: []), ('state_read', lambda f: {}), ('task_file', lambda k: k)):
        sv[n_], sg[n_] = sg.get(n_), f_
    try:
        with _c.redirect_stdout(io.StringIO()) as rp:
            spec_cmd(['show', 'T1', '--rules', '--all'])
        with _c.redirect_stdout(io.StringIO()) as rp_head:
            spec_cmd(['show', 'T1', '--rules'])
        with _c.redirect_stdout(io.StringIO()) as rp_own:   # no sibling rule: the head still names --all
            spec_cmd(['show', 'T3', '--rules'])
        with _c.redirect_stdout(io.StringIO()) as rp_id:
            spec_cmd(['show', 'T1', '--ids', 'S2'])
    finally:
        sg.update(sv)
    expect('spec show --rules --all: this task\'s rules, the spec\'s other S-ids on the OTHER line, never a removed rule; --rules: texts + the OTHER count; --ids: those rules only',
           'S1 one |' in rp.getvalue() and 'OTHER S-ids' in rp.getvalue() and rp.getvalue().rstrip().endswith('S2') and 'S3' not in rp.getvalue()
           and rp_head.getvalue().splitlines()[0] == 'S1 one' and 'OTHER S-ids of the spec: 1 ' in rp_head.getvalue() and rp_id.getvalue().strip() == 'S2 two |'
           and 'OTHER S-ids of the spec: 0 (acceptance and this list: --rules --all' in rp_own.getvalue())
    bd = tempfile.mkdtemp(); bf = os.path.join(bd, 'b.md')
    open(bf, 'w', encoding='utf-8').write('# W\n## Repos\n| Repo | X |\n|---|---|\n| r1 | a |\n| r2 | b |\n## Agents\n| Agent | Items | Repos |\n|---|---|---|\n'
                                          '| A | T1 | r1 |\n| B | T2 | r1 |\n## Rule changes\n- T2 only\n')
    with _c.redirect_stdout(io.StringIO()) as bp:
        brief_cmd([bf, 'A'])
    open(bf, 'w', encoding='utf-8').write('# Wave\nshared line\n# Brief A\n## Ownership\n| Agent | Items |\n|---|---|\n| A | T1 |\nA prose\n'
                                          '# Brief B\n## Ownership\n| Agent | Items |\n|---|---|\n| B | T2 |\nB prose\n')
    with _c.redirect_stdout(io.StringIO()) as bp2:
        brief_cmd([bf, 'A'])
    open(bf, 'w', encoding='utf-8').write('# Wave\n## Agents\n| Agent | Items |\n|---|---|\n| A | T1 |\n| B | T5 |\n# Bug-fix brief: T5\n## Ownership\n| Agent | Repo |\n|---|---|\n| B | r1 |\nfix T5\n')
    with _c.redirect_stdout(io.StringIO()) as bp3:
        brief_cmd([bf, 'B'])
    with _c.redirect_stdout(io.StringIO()) as bp4:
        brief_cmd([bf, 'A'])
    shutil.rmtree(bd, ignore_errors=True)
    expect('brief: a bug-fix section added to a wave brief stays its agent\'s (its first row is in the wave table), named for the others',
           'fix T5' in bp3.getvalue() and 'fix T5' not in bp4.getvalue() and 'Bug-fix brief: T5' in bp4.getvalue())
    expect('brief <file> <agent>: the Sections map, its own Agents row, the Repos rows it names, every prose line',
           bp.getvalue().startswith('Sections: L2-6 Repos · L7-11 Agents') and '| A | T1 |' in bp.getvalue() and '| B |' not in bp.getvalue()
           and '| r1 |' in bp.getvalue() and '| r2 |' not in bp.getvalue() and '- T2 only' in bp.getvalue())
    expect('brief: a "# " section per agent -> its own and the shared text, the others named by range, never printed',
           'shared line' in bp2.getvalue() and 'A prose' in bp2.getvalue() and 'B prose' not in bp2.getvalue() and 'L9-14 Brief B' in bp2.getvalue())
    expect('mr-title refusal: a filled example of the format', _title_example() and '{' not in _title_example())

    fd, path = tempfile.mkstemp(suffix='.json')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'tasks': {'T1': {'mergeAfter': ['web!5>api!3', 'other!5>api!4']}}}, f)
    err = io.StringIO()
    with _c.redirect_stderr(err):
        out = unmerged_producers('group/web', '5', lambda r, i: 'opened', tracking=path)
    os.remove(path)
    expect('the open producer is found', out == [('api!3', 'opened', 'T1')])
    expect('a pair naming another repo is reported', 'names repo other' in err.getvalue())
    expect('merge_word reads the last line', merge_word('x\nWAIT') == 'WAIT' and merge_word('x') == 'NOT_MERGED')
    # merge gate over the adapter verbs (_host faked)
    g = globals()
    saved = {k: g[k] for k in ('_host', 'remote', 'unmerged_producers', '_progress', 'kit_path', 'merge_loop_gap') if k in g}
    old = '2020-01-01T00:00:00Z'
    calls = []

    def fake(runs=(), cfg=True, hp=None, put=None):
        st = {'merged': False}

        def h(verb, **a):
            calls.append((verb, a))
            if verb == 'mr.merge':
                st['merged'] = put is None and not a.get('auto')
                return put or {}
            if verb == 'mr.get':
                return {'state': 'merged'} if st['merged'] else {'state': 'opened', 'sha': 'abc', 'source_branch': 'f/x', 'target_branch': 'main', 'updated_at': old, 'head_pipeline': hp}
            return {'ci.runs': list(runs) if isinstance(runs, tuple) else runs, 'ci.config': cfg, 'mr.update': {'web_url': 'u'}}.get(verb, {})
        return h
    merged = lambda: [a for v, a in calls if v == 'mr.merge']
    sleep0, time.sleep = time.sleep, lambda s: None   # fake clock: re-read waits cost nothing
    mt = tempfile.mkdtemp()
    try:
        g['remote'] = lambda wt: ('gitlab', 'g/r'); g['unmerged_producers'] = lambda *a, **k: []; g['_progress'] = lambda m: None
        g['kit_path'] = lambda n, **k: os.path.join(tempfile.mkdtemp(dir=mt), 'tracking.json')   # a fresh tracking file per call
        g['merge_loop_gap'], g['_host'] = lambda *a: '', fake()
        expect('CI, no head pipeline after 5 min: NOT_MERGED, no merge', merge_word(auto_merge('.', '7', max_wait=0)) == 'NOT_MERGED' and not merged())
        calls.clear(); g['_host'] = fake(runs=[{'id': 9, 'sha': 'abc', 'status': 'failed'}])
        expect('no head pipeline yet but a red run of the head: PIPELINE_FAILED, no merge call', merge_word(auto_merge('.', '7', max_wait=0)) == 'PIPELINE_FAILED' and not merged())
        calls.clear(); g['_host'] = fake(runs=[{'id': 9, 'sha': 'abc', 'status': 'success'}, {'id': 8, 'sha': 'abc', 'status': 'failed'}])
        auto_merge('.', '7', max_wait=0)
        expect('one green run of the head never merges at once: auto stays on', [a.get('auto') for a in merged()] == [True])
        calls.clear(); g['_host'] = fake(runs={'raw': 'error: 500'})
        expect('a failed pipeline query is WAIT, no merge call', merge_word(auto_merge('.', '7', max_wait=0)) == 'WAIT' and not merged())
        calls.clear(); g['_host'] = fake(cfg=False, hp={'id': None, 'status': 'unknown', 'why': 'HTTP 502'})
        res = auto_merge('.', '7', max_wait=0)
        expect('a CI that could not be read is WAIT with its reason, never "no CI": no merge call', merge_word(res) == 'WAIT' and 'HTTP 502' in res and not merged())
        no = fake(hp={'id': 1, 'status': 'running'}, put={'raw': 'null\nhost mr.merge failed: no auto merge on Azure: why'})
        armed = lambda v, **a: {**no(v, **a), **({'merge_when_pipeline_succeeds': True} if v == 'mr.get' else {})}
        res = [auto_merge('.', '7', max_wait=0) for g['_host'] in (no, armed)]
        expect('a host without auto merge: NOT_MERGED with its reason, never SCHEDULED, one already on there is named', all(merge_word(r) == 'NOT_MERGED' and r.startswith('!7: no auto merge on Azure: why') for r in res)
               and ['already on' in r for r in res] == [False, True])
        calls.clear(); g['_host'] = lambda verb, **a: calls.append((verb, a)) or {'raw': 'null'}
        res = auto_merge('.', '7', max_wait=0)
        expect('no MR state: mr.get retried once, WAIT names the project and the reply', merge_word(res) == 'WAIT' and 'g/r' in res
               and "'raw': 'null'" in res and [v for v, _ in calls] == ['mr.get', 'mr.get'])
        from crafty.lib import process_gates
        hold0, process_gates.live_hold = process_gates.live_hold, lambda *a: 'HELD r!7: main deploys to customers'
        calls.clear(); g['_host'] = fake(cfg=False); r = auto_merge('.', '7', max_wait=0)
        expect('a live deploy branch with no owner word: HELD, no merge call', merge_word(r) == 'HELD' and not merged())
        for still, said in ((False, False), (True, True)):   # armed earlier: the schedule is taken back
            seen = []
            def arm(v, still=still, **a):
                seen.append(v)
                armed_now = v == 'mr.get' and (still or 'mr.unauto' not in seen)
                return {**fake(cfg=False)(v, **a), **({'merge_when_pipeline_succeeds': True} if armed_now else {})}
            g['_host'] = arm
            r = auto_merge('.', '7', max_wait=0)
            expect('HELD on an armed MR: unscheduled, a schedule still on is named', merge_word(r) == 'HELD' and 'mr.unauto' in seen and ('NOT confirmed cancelled' in r) == said)
        process_gates.live_hold = lambda *a: f'r!7: {kproc.LOOKUP_TIMED_OUT}'
        calls.clear(); g['_host'] = fake(cfg=False); r = auto_merge('.', '7', max_wait=0)
        expect('a timed-out word lookup is WAIT, never HELD, and merges nothing', merge_word(r) == 'WAIT' and not merged())
        g['_host'] = arm; r = auto_merge('.', '7', max_wait=0)
        expect('the same on an armed MR still on: WAIT, the schedule named', merge_word(r) == 'WAIT' and 'NOT confirmed cancelled' in r)
        process_gates.live_hold = hold0

        def late(*a):
            raise SystemExit(kproc.LOOKUP_TIMED_OUT)
        am0, g['_auto_merge'] = g['_auto_merge'], late
        expect('a lookup that stops the merge ends in WAIT', merge_word(auto_merge('.', '7', max_wait=0)) == 'WAIT')

        def broken(*a):
            raise SystemExit('CLI not found')
        g['_auto_merge'] = broken
        refused('any other stop still stops the merge', lambda: auto_merge('.', '7', max_wait=0), 'CLI not found')
        g['_auto_merge'] = am0
        def nd(body):   # a fake per case: merged state carries from mr.merge to the re-read
            f = fake(cfg=False)
            return lambda v, **a: dict(f(v, **a), description=body) if v == 'mr.get' else f(v, **a)
        ok = [merge_word(auto_merge('.', '7')) for g['_host'] in (nd('Testing doc:\n\nNone of the old steps'), nd('- Testing doc: none yet, link below'))]
        calls.clear(); g['_host'] = nd('Fix x\n- Testing doc: none · Sibling MRs: -')
        r = auto_merge('.', '7'); none_merged = not merged()
        calls.clear(); g['_host'] = nd('- Testing doc: https://doc/1 (none of the old steps)')
        expect('MR body "Testing doc: none": NOT_MERGED, no merge call; a linked doc merges', merge_word(r) == 'NOT_MERGED' and 'Testing doc: none' in r
               and none_merged and merge_word(auto_merge('.', '7')) == 'MERGED' and ok == ['MERGED', 'MERGED'])
        st0, modes = CFG.get('steps'), []
        for mode in ('block', 'warn', 'off'):
            CFG['steps'] = {**(st0 or {}), 'dev': {'gate': {'merge': mode}}}; calls.clear(); g['_host'] = nd('- Testing doc: none'); modes.append(merge_word(auto_merge('.', '7')))
        CFG.pop('steps') if st0 is None else CFG.update(steps=st0)
        expect('the docs rule at a merge: block refuses, warn and off merge', modes == ['NOT_MERGED', 'MERGED', 'MERGED'])
        tt0 = g['TRACKER_TYPE']; g['TRACKER_TYPE'] = 'clickup'
        calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: pending'); rp = auto_merge('.', '7'); pend = not merged()
        g['OVERRIDE'] = 'owner: waive the local loop'; calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: pending')
        ro = merge_word(auto_merge('.', '7')); g['OVERRIDE'] = ''
        expect('merge --override (a loop / repro waiver) still needs the task\'s testing docs: NOT_MERGED', ro == 'NOT_MERGED' and not merged())
        calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: [d](https://doc/1)\n- Testing doc (AI): https://doc/2'); g['TRACKER_TYPE'] = tt0
        expect('MR with a task link: "Testing doc: pending" NOT_MERGED, a linked doc merges', merge_word(rp) == 'NOT_MERGED' and pend and merge_word(auto_merge('.', '7')) == 'MERGED')
        kl0, logged = g['kitlog'], []; g['kitlog'] = lambda *a: logged.append(a); g['TRACKER_TYPE'] = 'clickup'; g['NO_DOCS'] = 'foundation area M'
        try:
            calls.clear(); g['_host'] = nd('https://app.clickup.com/t/9\n- Testing doc: none'); rx = merge_word(auto_merge('.', '7'))
        finally:
            g['kitlog'], g['NO_DOCS'], g['TRACKER_TYPE'] = kl0, '', tt0
        expect('merge --no-docs: a foundation area\'s task MR with no / "none" doc lines merges, the exemption logged with its reason',
               rx == 'MERGED' and [x[1] for x in logged if x[1] == 'docs-exempt'] and any(x[2].get('reason') == 'foundation area M' for x in logged if x[1] == 'docs-exempt'))
        pr0, tag0 = g['_pub_read'], g['TAG']; g['TAG'] = 'CU-'; g['TRACKER_TYPE'] = 'clickup'
        g['_pub_read'] = lambda key: {'url': f'https://d/{key.split(":")[1]}'} if key.startswith('T7:') and not key.endswith(g.get('_nodoc', '-')) else {}
        tb = lambda body: (lambda f: lambda v, **a: dict(f(v, **a), source_branch='f/CU-T7-x') if v == 'mr.get' else f(v, **a))(nd(body))
        lb = 'https://app.clickup.com/t/T7\n## Links\n- Testing doc: pending\n\n' + FOOTER
        calls.clear(); g['_host'] = tb(lb); rf = merge_word(auto_merge('.', '7')); up = [a.get('body', '') for v, a in calls if v == 'mr.update']
        g['kitlog'], g['NO_DOCS'] = (lambda *a: None), 'foundation area M'
        calls.clear(); g['_host'] = tb(lb); rnd = merge_word(auto_merge('.', '7')); upn = [a.get('body', '') for v, a in calls if v == 'mr.update']
        g['kitlog'], g['NO_DOCS'] = kl0, ''
        expect('merge --no-docs never drops a task\'s published docs: it merges and still writes their lines (a waiver changes when, not what)',
               rnd == 'MERGED' and any('https://d/testing-doc' in b for b in upn))
        g['_host'] = tb(lb.replace('pending', 'none')); rnone = merge_word(auto_merge('.', '7')); rt0, ups = g['read_tracking'], []
        g['read_tracking'] = lambda *a: {'tasks': {'T7': {'mrs': ['o/web!5', 'web!6']}}}
        g['_host'] = lambda v, **a: (ups.append(a) or {'web_url': 'u'}) if v == 'mr.update' else ({'state': 'opened', 'title': 't', 'description': 'x\n- **Sibling MRs:** none'} if a.get('repo') == 'o/web' else {})
        cfg0 = g['CFG']; g['CFG'] = {}   # hermetic: a live repos[] entry 'web' would rewrite o/web!5
        with _c.redirect_stderr(io.StringIO()):
            rr = refresh_mr_docs('T7', 'github', states=(rst := []))
        g['read_tracking'], g['CFG'] = rt0, cfg0; rfin = rr == ['o/web!5'] and rst == [('o/web!5', 'opened', True), ('web!6', 'unreadable', False)] and 'Testing doc (AI): https://d/testing-ai' in ups[0]['body'] and 'web!6' in ups[0]['body'] and rnone == 'MERGED'
        g['_nodoc'] = 'testing-ai'; calls.clear(); g['_host'] = tb(lb); rn = auto_merge('.', '7'); nm = not merged()
        wl, miss = with_doc_lines(lb, 'T7'); wm = with_doc_lines(lb.replace('- Testing doc: pending', '- Testing doc: https://d/T8-doc\n- Testing doc: pending'), 'T7')[0]; g.pop('_nodoc')
        g['_pub_read'] = lambda key: {'rounds': [{'body': g['_aib']}]} if key == 'T7:testing-ai' else {}
        fb = lambda: (lambda f: lambda v, **a: dict(f(v, **a), source_branch='fix/CU-T7-x') if v == 'mr.get' else f(v, **a))(nd('x'))
        lw0, g['_loop_waived'] = g['_loop_waived'], lambda tid: False   # hermetic: no decide check child
        g['_aib'] = '| A1 | regression | s | ok | PASS | [j](https://j) |'; calls.clear(); g['_host'] = fb(); rb = auto_merge('.', '7'); bnm = not merged()
        g['_aib'] += '\n| A0 | repro | the bug, then the fix | 500, then 200 | PASS | [j](https://j) |'; calls.clear(); g['_host'] = fb()
        expect('merge: a bug fix (branch fix/) whose AI doc has no repro row: NOT_MERGED, no merge call; with one: MERGED',
               merge_word(rb) == 'NOT_MERGED' and 'no local reproduction' in rb and bnm and merge_word(auto_merge('.', '7')) == 'MERGED')
        g['_loop_waived'] = lw0
        g['_pub_read'], g['TAG'], g['TRACKER_TYPE'] = pr0, tag0, tt0
        expect(f'merge: a task MR without doc lines (or "none") gets them from the published docs and merges; finish writes them into tracked open MRs; a doc not published: NOT_MERGED naming it ({rf}, {miss})',
               rf == 'MERGED' and rfin and up and '## Links\n- Testing doc: https://d/testing-doc\n- Testing doc (AI): https://d/testing-ai\n' in up[0] and 'pending' not in up[0]
               and merge_word(rn) == 'NOT_MERGED' and 'testing-ai' in rn and nm and miss == ['testing-ai'] and 'Testing doc: https://d/testing-doc' in wl and 'pending' not in wl and '- Testing doc: https://d/T8-doc' in wm and 'pending' not in wm)   # several tasks: lines merged
        # neutral: no steps.policy.gates -> no doc lines or refusals
        g['CFG']['steps'] = {}; g['TRACKER_TYPE'] = 'clickup'; g['TAG'] = 'CU-'
        g['_pub_read'] = lambda key: {}
        calls.clear(); g['_host'] = tb('https://app.clickup.com/t/T7\n- Testing doc: none'); n1 = merge_word(auto_merge('.', '7')); n1u = [v for v, _ in calls if v == 'mr.update']
        calls.clear(); g['_host'] = fb(); n2 = merge_word(auto_merge('.', '7'))
        hk = os.path.join(tempfile.mkdtemp(), 'gate.py')
        with open(hk, 'w', encoding='utf-8') as fh:
            fh.write('import json, sys\np = json.load(sys.stdin)\nprint(p["gate"] + " says no to " + p["mr"])\nsys.exit(0 if p["branch"].startswith("ok/") else 1)\n')
        g['CFG']['steps'] = {'policy': {'gates': {'merge': f'"{sys.executable}" "{hk}"'}}}
        calls.clear(); g['_host'] = tb('x'); n3 = auto_merge('.', '7'); n3m = not merged()
        hok = process_gate('merge', {'mr': 'g/r!7', 'branch': 'ok/x'})
        shutil.rmtree(os.path.dirname(hk), ignore_errors=True)
        g['CFG']['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}
        g['_pub_read'], g['TAG'], g['TRACKER_TYPE'] = pr0, tag0, tt0
        expect(f'steps.policy.gates unset: a task MR with no / "none" doc lines and a bug fix with no repro row merge, no body rewrite; a hook gate refuses with its stdout, exit 0 passes ({n1}, {n2}, {n3!r})',
               n1 == 'MERGED' and not n1u and n2 == 'MERGED' and merge_word(n3) == 'NOT_MERGED' and 'merge says no to g/r!7' in n3 and n3m and hok[0] and hok[2].endswith(f'"{hk}"'))
        calls.clear(); g['_host'] = fake(cfg=False)
        hd = auto_merge('.', '7', head='abd'); hdm = not merged()
        expect('merge --head names another head than the MR has: NOT_MERGED, no merge call', hd.startswith('HEAD MOVED') and merge_word(hd) == 'NOT_MERGED' and hdm)
        expect('no CI config: merged at once, not merge-when-green', merge_word(auto_merge('.', '7')) == 'MERGED' and merged() and not merged()[0]['auto'])
        kg0, seen_c = kproc.git, []
        g['_host'] = (lambda f: lambda v, **a: dict(f(v, **a), sha='abc', target_branch='main', has_conflicts=True) if v == 'mr.get' else f(v, **a))(fake(cfg=False))
        try:
            for code in (1, 0):   # the trial merge conflicts, then does not
                kproc.git = lambda d, *a, code=code, **k: kproc.ExeResult(code if a[0] == 'merge-tree' else 0, '', '')
                calls.clear(); seen_c.append((merge_word(auto_merge('.', '7')), bool(merged())))
            for hps in ('failed', 'running', 'success'):   # after the merge call: an old flag hides no pipeline
                mr = {'state': 'opened', 'sha': 'abc', 'target_branch': 'main', 'has_conflicts': True, 'head_pipeline': {'id': 1, 'status': hps}}
                seen_c.append(merge_word(_final(lambda v, **a: mr if v == 'mr.get' else {}, '7', {}, 'success', 'g/r', 'abc', 'main', '.')))
            asked_c = []
            kproc.git = lambda d, *a, **k: asked_c.append(a) or kproc.ExeResult(0 if a[0] == 'merge-tree' else 1, '', '')
            seen_c += [really_conflicts(mr, '.'), '+refs/heads/main:refs/remotes/origin/main' in asked_c[0]]   # a failed fetch: the flag stands
        finally:
            kproc.git = kg0
        expect(f'merge: the host\'s conflict flag is proved by a trial merge here; an old flag stops no merge ({seen_c})', seen_c == [('CONFLICT', False), ('MERGED', True), 'PIPELINE_FAILED', 'WAIT', 'WAIT', True, True])
        repos0 = CFG.get('repos'); CFG['repos'] = [{'name': 'r', 'ci': {'mrPipelines': False}}]
        from crafty.lib import pipes as pp
        pm0, pp.proof_missing = pp.proof_missing, lambda *a: []   # the record itself: test_pipes.py
        gl0, kproc.git_lines = kproc.git_lines, lambda *a, **k: ['api/a.py', 'web/a.py']   # git's own change list
        try:
            calls.clear(); g['_host'] = fake()
            expect('repos[].ci.mrPipelines false: no pipeline wait, merged at once', merge_word(auto_merge('.', '7', max_wait=0)) == 'MERGED'
                   and merged() and not merged()[0]['auto'] and not [v for v, _ in calls if v.startswith('ci.')])
            pp.proof_missing = lambda *a: ['targeted tests']; calls.clear(); g['_host'] = fake(hp={'id': 1, 'status': 'success'})
            r = auto_merge('.', '7', max_wait=0)
            expect('repos[].ci.mrPipelines false, no local test recorded for the head: NOT_MERGED with the check command, no merge call',
                   merge_word(r) == 'NOT_MERGED' and '-Step test -Touched' in r and not merged())
            cm0, pp.changed_modules = pp.changed_modules, lambda w, files, sha='': sorted({f.split('/')[0] for f in files})
            pp.proof_missing = lambda w, sha, d='': ['build'] if d == 'web' else []; calls.clear(); r = auto_merge('.', '7', max_wait=0)
            expect('a passed check of one module clears no other changed one: only that one is asked', merge_word(r) == 'NOT_MERGED' and 'no local build of web' in r and '/api"' not in r and not merged())
            lists = lambda ch: (lambda f: lambda v, **a: ch if v == 'mr.changes' else f(v, **a))(fake())
            cut = []
            for ch in (None, {'changes': []}, {'changes': [{'new_path': 'api/a.py'}], 'overflow': True}):
                calls.clear(); g['_host'] = lists(ch); r = auto_merge('.', '7', max_wait=0); cut.append('no local build of web' in r and not merged())
            kproc.git_lines = lambda *a, **k: []; r = auto_merge('.', '7', max_wait=0); cut.append('could not be read' in r and not merged())
            kproc.git_lines = lambda *a, **k: ['api/a.py', 'web/a.py']
            expect(f'a change list that is cut, empty or not read: git names the changed modules, else no merge ({cut})', cut == [True] * 4)
            pp.changed_modules, pp.proof_missing = cm0, lambda *a: ['targeted tests']
            CFG['repos'][0]['localTest'] = 'none'; calls.clear(); g['_host'] = fake()
            r = auto_merge('.', '7', max_wait=0); del CFG['repos'][0]['localTest']
            readme_only = lambda over: (lambda f: lambda v, **a: {'changes': [{'new_path': 'README.md'}], 'overflow': over} if v == 'mr.changes' else f(v, **a))(fake())
            g['_host'] = readme_only(False); rd = auto_merge('.', '7', max_wait=0)
            g['_host'] = readme_only(True); rc = auto_merge('.', '7', max_wait=0)
            expect('no proof asked for localTest none or a docs-only change; a cut change list is asked',
                   [merge_word(x) for x in (r, rd, rc)] == ['MERGED', 'MERGED', 'NOT_MERGED'])
            fm0, asked, pp.full_missing = pp.full_missing, [], lambda w, sha, tgt, rows: asked.append([x['dir'] for x in rows]) or [('api', 'no full test run', sha)]
            pp.proof_missing = lambda *a: []
            CFG['repos'] = [{'name': 'r', 'target': 'main', 'ci': {'mrPipelines': False, 'fullTests': [{'dir': 'api', 'cmd': 'x', 'paths': ['shared/**']}, {'dir': 'web', 'cmd': 'y'}]}}]
            diff = lambda *fs, over=False: (lambda f: lambda v, **a: {'changes': [{'new_path': x} for x in fs], 'overflow': over} if v == 'mr.changes' else f(v, **a))(fake())
            full = []
            for fs, over in ((('shared/a.py', 'docs/x.py'), False), (('api/a.py',), True), ((), False), (('docs/x.py',), False), (('api/README.md',), False)):
                calls.clear(); asked.clear(); g['_host'] = diff(*fs, over=over)
                full.append((merge_word(auto_merge('.', '7', max_wait=0)), asked[0] if asked else None, bool(merged())))
            pp.full_missing = lambda w, sha, tgt, rows: []
            calls.clear(); g['_host'] = diff('api/a.py'); ok = merge_word(auto_merge('.', '7', max_wait=0))
            pp.full_missing = lambda w, sha, tgt, rows: asked.append(rows) or [('api', 'no full test run', sha)]
            CFG['repos'][0]['target'] = 'release'; asked.clear(); calls.clear(); g['_host'] = diff('api/a.py'); side = (merge_word(auto_merge('.', '7', max_wait=0)), asked[:])
            pp.full_missing = fm0
            expect(f'repos[].ci.fullTests: no merge before the full tests of each changed app are green on this commit; a cut or empty change list asks for all, an app not changed, docs only or another target for none ({full}, {ok}, {side})',
                   full[:3] == [('NOT_MERGED', ['api'], False), ('NOT_MERGED', ['api', 'web'], False), ('NOT_MERGED', ['api', 'web'], False)] and full[3:] == [('MERGED', None, True)] * 2 and ok == 'MERGED' and side == ('MERGED', []))
            CFG['repos'] = [{'name': 'r', 'ci': {'mrPipelines': True}}]; calls.clear(); g['_host'] = fake(cfg=False)
            expect('repos[].ci.mrPipelines true (an external CI): no result yet is never "no CI": no merge call', merge_word(auto_merge('.', '7', max_wait=0)) != 'MERGED' and not merged())
        finally:
            pp.proof_missing, kproc.git_lines = pm0, gl0
            CFG.pop('repos') if repos0 is None else CFG.update(repos=repos0)
        from _kit import jsonio as jio
        from crafty.lib import process_gates as pg   # a merge order only the run's brief states
        sr0, rt0, mt0, tk0 = pg.stated_run, g['read_tracking'], g['_mr_task'], g['task']
        store = {'tasks': {'T1': {'mrs': ['g/r!7']}, 'T2': {'mrs': ['g/x-api!3']}}}
        ust = jio.update_tracking; jio.update_tracking = lambda fn: fn(store)
        ps, live, arm = {'3': 'opened'}, fake(cfg=False), {'merge_when_pipeline_succeeds': True, 'sha': 'abc1234'}
        stuck = []   # non-empty: the host does not cancel
        order = lambda v, **a: {**live(v, **a), **arm} if v == 'mr.get' else (live(v, **a), arm.clear() if v == 'mr.unauto' and not stuck else None)[0]
        store['automerge'] = {'g/r!7': {'sha': 'abc'}, 'g/r!8': {}}
        ta = {'cart': ['T1'], 'pay-api': ['T2'], 'docs': ['T3']}
        said = lambda o: lambda t: ('wave.md', ta, {'cart': [], 'pay-api': [], 'docs': [], **o})
        pg.stated_run = said({'cart': ['pay-api', 'docs']})
        g['read_tracking'], g['_mr_task'], g['task'] = (lambda *a: store), (lambda *a: 'T1'), (lambda t: {'status': 'closed'})
        hs0, g['_host_mr_state'] = g['_host_mr_state'], lambda h, p, r, i: ps.get(str(i), 'opened')
        kept = lambda: [x.split('>')[1].split('/')[-1] for x in store['tasks']['T1'].get('statedAfter') or []]
        try:
            calls.clear(); g['_host'] = order; r = auto_merge('.', '7', head='abc1234')
            expect(f'merge: an area the brief merges first is still open: WAIT naming it, its schedule cancelled, no merge call, the pair kept for track run ({r})',
                   merge_word(r) == 'WAIT' and 'waiting for producer' in r and 'area pay-api, task T2' in r and 'wave.md' in r and not merged() and kept() == ['x-api!3']
                   and [v for v, _ in calls if v == 'mr.unauto'] == ['mr.unauto'] and list(store['automerge']) == ['g/r!8'] and 'NOT confirmed' not in r
                   and store['tasks']['T1'].get('mergeHeads') == {'g/r!7': 'abc1234'})
            um, g['unmerged_producers'] = g['unmerged_producers'], lambda *a, **k: [('api!3', 'opened', 'T2')]; r = auto_merge('.', '7', head='def'); g['unmerged_producers'] = um
            expect('merge: a registered producer is open: WAIT, the reviewed head kept for track run, an older one on another task moved along', merge_word(r) == 'WAIT' and store['tasks']['T2'].pop('mergeHeads', '') == {'g/r!7': 'def'} == store['tasks']['T1'].get('mergeHeads'))
            um, g['unmerged_producers'] = g['unmerged_producers'], lambda *a, **k: [('api!3', 'closed', 'T2')]; r = auto_merge('.', '7', head='def'); g['unmerged_producers'] = um
            expect('merge: a closed producer keeps the reviewed head too', merge_word(r) == 'NOT_MERGED' and store['tasks']['T2'].pop('mergeHeads', '') == {'g/r!7': 'def'})
            for bad in (None, {}, 'boom'):   # the re-read after the cancel fails
                arm['merge_when_pipeline_succeeds'] = True; cut = []
                g['_host'] = lambda v, **a: bad if v == 'mr.get' and cut else (order(v, **a), cut.append(1) if v == 'mr.unauto' else None)[0]
                r = auto_merge('.', '7')
                expect(f'merge: a failed re-read after the cancel ({bad!r}) is said, never counted as cancelled', r.startswith('its scheduled merge is NOT confirmed') and merge_word(r) == 'WAIT')
            g['_host'] = order
            stuck.append(1); arm['merge_when_pipeline_succeeds'] = True; r = auto_merge('.', '7')
            expect('merge: a schedule the host kept is said first', r.startswith('its scheduled merge is NOT confirmed cancelled') and merge_word(r) == 'WAIT')
            arm.clear(); pg.stated_run = said({}); calls.clear()
            expect('merge: a corrected brief lifts the hold and its stored pair', merge_word(auto_merge('.', '7')) == 'MERGED' and kept() == [])
            live = fake(cfg=False); ta['last'] = ['T4']; store['tasks']['T4'] = {'mrs': ['g/r!7']}
            pg.stated_run = said({'pay-api': ['cart'], 'last': ['pay-api']}); calls.clear(); r = auto_merge('.', '7')
            expect(f'merge: two MRs that wait for each other (areas share one): NOT_MERGED naming both, no pair kept ({r})',
                   merge_word(r) == 'NOT_MERGED' and 'wait for each other' in r and not merged() and kept() == [])
            ta.pop('last'); store['tasks'].pop('T4'); pg.stated_run = said({'cart': ['pay-api', 'docs']})
            store['tasks']['T2'] = {'mrs': ['g/r!7']}; store['tasks']['T3'] = {'done': True}
            expect('merge: a producer area whose task shares this MR never holds it', merge_word(auto_merge('.', '7')) == 'MERGED')
            live = fake(cfg=False); store['tasks'].pop('T3'); store['tasks'].pop('T2'); g['task'] = lambda t: {'status': 'in progress'}; calls.clear(); r = auto_merge('.', '7')
            expect('merge: a producer area without an MR yet: WAIT', merge_word(r) == 'WAIT' and 'it has no MR yet' in r and not merged())
            store['tasks'].update(T2={'mrs': ['g/x-api!3']}, T3={'done': True}); ps['3'] = 'merged'; calls.clear()
            expect('merge: every producer merged, or finished without an MR: MERGED', merge_word(auto_merge('.', '7')) == 'MERGED')
            pins = lambda: [t.get('mergeHeads') for t in store['tasks'].values() if t.get('mergeHeads')]
            live = fake(cfg=False); arm['sha'] = 'abc1234'; store['tasks']['T1']['mergeHeads'] = {'g/r!7': 'fffffff'}; r = auto_merge('.', '7', head='eeeeeee')
            expect('merge: a head the MR does not have leaves the kept one', merge_word(r) == 'NOT_MERGED' and 'HEAD MOVED' in r and pins() == [{'g/r!7': 'fffffff'}])
            auto_merge('.', '7', head='abc1234')
            expect(f'merge: a kept head follows a later review ({pins()})', pins() == [{'g/r!7': 'abc1234'}])
        finally:
            pg.stated_run, g['read_tracking'], g['_mr_task'], g['task'], g['_host_mr_state'], jio.update_tracking = sr0, rt0, mt0, tk0, hs0, ust
        repos0 = CFG.get('repos'); CFG['repos'] = [{'name': 'r', 'target': 'main', 'ci': {'requiredJobs': [{'job': 'unit-test-api', 'paths': ['api/**']}]}}]
        try:
            got = {}
            for js, play in (('manual', {'id': 9}), ('manual', {}), ('failed', {}), ('success', {})):   # the pipeline is green in all four
                base = fake(hp={'id': 5, 'status': 'success'}); calls.clear()
                g['_host'] = lambda v, **a: {'ci.jobs': [{'id': 9, 'name': 'unit-test-api', 'status': js}], 'ci.play': play, 'mr.changes': {'changes': [{'new_path': 'api/A.java', 'old_path': 'api/A.java'}]}}[v] \
                    if v in ('ci.jobs', 'ci.play', 'mr.changes') else base(v, **a)
                with _c.redirect_stderr(io.StringIO()):
                    got[js + str(len(play))] = (merge_word(auto_merge('.', '7')), len(merged()))
            expect(f'merge: a required CI job (repos[].ci.requiredJobs) that is not green stops a green pipeline ({got})',
                   got == {'manual1': ('WAIT', 0), 'manual0': ('NOT_MERGED', 0), 'failed0': ('PIPELINE_FAILED', 0), 'success0': ('MERGED', 1)})
        finally:
            CFG.pop('repos') if repos0 is None else CFG.update(repos=repos0)
        calls.clear(); g['_host'] = fake(hp={'status': 'running'}, put={'state': 'opened'})
        expect('running checks, nothing scheduled: WAIT', merge_word(auto_merge('.', '7')) == 'WAIT' and merged()[0]['auto'])
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'ci_quota_exceeded'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        r = auto_merge('.', '7')
        expect('infra-only job failures: INFRA retry, no merge', r.startswith('INFRA ci_quota_exceeded') and merge_word(r) == 'PIPELINE_FAILED' and not merged())
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'script_failure'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        expect('a script failure: fix it', 'fix it' in auto_merge('.', '7'))
        calls.clear(); g['_host'] = lambda v, **a: [{'status': 'failed', 'failure_reason': 'stuck_or_timeout_failure'}] if v == 'ci.jobs' else fake(hp={'status': 'failed', 'id': 9})(v, **a)
        r = auto_merge('.', '7')
        expect('a timeout: fix it, not INFRA', 'INFRA' not in r and 'fix it' in r)
        calls.clear(); g['_host'] = fake(hp={'status': 'running'}, put={'auto_merge': 'kit', 'auto_why': 'no check result'})
        r = auto_merge('.', '7')
        expect('kit-emulated merge-when-green: SCHEDULED, by whom and what it could not tell', merge_word(r) == 'SCHEDULED' and 'track run; no check result' in r)
        naps, nap0 = [], time.sleep; time.sleep = naps.append; auto_merge('.', '7'); time.sleep = nap0
        rem1, g['_remember_automerge'] = g['_remember_automerge'], lambda *a: False; r = auto_merge('.', '7'); g['_remember_automerge'] = rem1
        expect('kit-emulated: no re-read waits; a merge list that could not be written is NOT_MERGED', not naps and merge_word(r) == 'NOT_MERGED')
        late = fake(put={'auto_merge': 'kit'}); calls.clear()
        g['_host'] = lambda v, **a: dict(late(v, **a), head_pipeline={'status': 'failed' if merged() else 'running'}) if v == 'mr.get' else late(v, **a)
        expect('kit-emulated: checks that turn red during the call are PIPELINE_FAILED', merge_word(auto_merge('.', '7')) == 'PIPELINE_FAILED' and bool(merged()))
        g['_host'] = fake(hp={'status': 'running'}, put={'auto_merge': 'kit', 'auto_why': 'no check result'})
        seen, rem0, f = [], g['_remember_automerge'], g['_host']; g['_remember_automerge'] = lambda *a: seen.append(a) or True
        g['_host'] = lambda v, **a: {'sha': 'abc', 'changes': [{'old_path': 'a', 'new_path': 'a', 'diff': '@@ -1 +1 @@\n-x\n+y\n'}]} if v == 'mr.changes' else f(v, **a)
        auto_merge('.', '7'); g['_remember_automerge'] = rem0
        expect('SCHEDULED records the head, its diff key and the target', len(seen) == 1 and seen[0][:2] == ('g/r!7', 'abc') and bool(seen[0][2]) and seen[0][3] == 'main')
    finally:
        g.update(saved); time.sleep = sleep0; shutil.rmtree(mt, ignore_errors=True)
    # holdMerge, unreadable tracking, lost intent
    saved = {k: g[k] for k in ('_run', 'remote', 'unmerged_producers', 'kit_path')}
    cfg0, puts = dict(CFG), []
    try:
        g['remote'] = lambda wt: ('gitlab', 'g/web'); g['_run'] = lambda *a, **k: puts.append('called') or '{}'
        hm = [merge_word(auto_merge('.', '7')) for CFG['holdMerge'], CFG['steps'] in ((['web'], 0), (True, 0), ('web', 0), ([], {'buildy': {'merge': 'mr-only'}}))]
        expect('holdMerge list / true / str, mr-only: NOT_MERGED, no host call', hm == ['NOT_MERGED'] * 4 and not puts)
        CFG.pop('holdMerge'); CFG['steps'] = {'policy': {'gates': dict(LEGACY_GATES)}}
        fd, bad = tempfile.mkstemp(suffix='.json'); os.write(fd, b'{broken'); os.close(fd)
        w = saved['unmerged_producers']('g/web', '7', lambda r, i: 'merged', tracking=bad); os.remove(bad)
        expect('an unreadable tracking file is a wait', len(w) == 1 and 'unreadable' in w[0][0])
        g['unmerged_producers'] = lambda *a, **k: []
        g['kit_path'] = lambda n: os.path.join(tempfile.gettempdir(), 'no-such-dir-kit', 'x', 'tracking.json')
        err = io.StringIO()
        with _c.redirect_stderr(err):
            _remember_automerge('web!7')
        expect('a lost merge-when-green intent is reported', 'could not record' in err.getvalue())
    finally:
        g.update(saved); CFG.clear(); CFG.update(cfg0)
    sent, run0 = [], g['_run']
    g['_run'] = lambda argv, **k: sent.append(argv[-1]) or sent.append(open(argv[-1], encoding='utf-8').read()) or ''
    try:
        _tracker('comment', '1', 'x' * 300)
    finally:
        g['_run'] = run0
    expect('a 300-char tracker text goes via a temp file, then is removed', sent[1:] == ['x' * 300] and not os.path.exists(sent[0]))
    mrt = with_doc_lines(render_mr_body({'type': 'feat', 'change': 'x', 'summary': 'y', 'localEnv': 'none'}), '')[0] + '- Testing doc: https://d/1\n'
    expect('MR body: the rendered How tested is a table, all sections in order, a doc link the merge gate reads; a bullet list is flagged',
           _how_tested_table(mrt) and not _how_tested_table('## How tested\n- tests pass\n') and all(h in mrt for h in MR_SECTIONS) and doc_link_rx(docs()[0]).search(mrt))
    cfg0 = dict(CFG); CFG.clear(); CFG['gitHostType'] = 'github'
    expect('gitHostType, no gitHost: any origin', host_kind('git.corp.example') == 'github')
    expect('mr_word: PR on a GitHub host', mr_word('git.corp.example') == 'PR')
    CFG.clear(); expect('mr_word: GitLab MR, unknown host MR', (mr_word('gitlab.example.com'), mr_word('x.example')) == ('MR', 'MR')); CFG.update(cfg0)
    _process_selftest(expect, LEGACY_GATES)
    _report_selftest(expect)
    _precheck_selftest(expect)
    _publish_selftest(expect, refused)
    print(f'{fails} failure(s)')
    return 1 if fails else 0


# ---- selftest helpers: process gates, publish rounds, report adapters (offline)
def _process_selftest(expect, legacy):
    """process gates and tracker vocabulary: neutral (unset) vs today's legacy rows; one source of statuses; vendor branch ids."""
    g, cfg0 = globals(), json.loads(json.dumps(CFG))
    keep = {k: g[k] for k in ('TRACKER_TYPE', 'TAG', 'local_pass', '_pub_read')}
    try:
        g['local_pass'], g['_pub_read'] = (lambda t: (None, '')), (lambda k: {})
        gates = lambda x: CFG.update(steps={'policy': {'gates': dict(x)}})   # gates live at steps.policy.gates; docs at process.docs
        CFG['process'] = {}; gates({})
        p = {'task': 'T1', 'guide': None, 'ai': None, 't': {}, 'ts': {}}
        neutral = [process_gate(x, p)[0] for x in ('promote', 'merge', 'finish', 'bugFix', 'mrBody')]
        gates(legacy)
        strict = process_gate('finish', p)
        CFG['process'] = {'docs': []}
        nodocs = links_block('**Testing doc (human):** x\n\nbody', {'testing-doc': 'https://h'})
        CFG['process'] = {}; gates({'merge': 'builtin:noSuch'})
        unknown = process_gate('merge', p)
        expect(f'process gates: unset = all five pass with no docs; legacy finish refuses without the AI doc; an unknown built-in refuses; '
               f'process.docs [] = no links block ({strict[1][:40]!r})', all(neutral) and not strict[0] and 'no AI testing doc' in strict[1]
               and nodocs == '**Testing doc (human):** x\n\nbody' and not unknown[0] and 'no such built-in' in unknown[1])
        one = lambda keys: [{'key': x, 'label': f'Doc {x}'} for x in keys]
        gates(legacy); CFG['process'] = {'docs': one(['testing-doc'])}
        h1 = process_gate('finish', {**p, 'guide': 'https://h/g'})
        h0 = process_gate('finish', p)
        CFG['process'] = {'docs': one(['testing-ai'])}
        a1 = process_gate('finish', {**p, 'ai': 'https://h/a'})
        lb = links_block('body', {'testing-doc': 'https://h/g', 'testing-ai': 'https://h/a'})
        CFG['process'] = {'docs': []}
        n0 = process_gate('finish', p)
        expect('process.docs drives finish: one human doc needs no AI doc, one AI doc no guide, [] none; the local loop gate always holds;'
               ' the links block lists only configured docs',
               all('local test loop' in x[1] for x in (h1, a1, n0)) and 'no human testing doc' in h0[1]
               and lb == '**Doc testing-ai:** [open](https://h/a)\n\nbody')
        CFG['process'], CFG['docs'] = {}, {'testingDocs': 'human'}; gates(legacy)   # owner 2026-12-15: human doc only, no local loop
        hu = (sorted(need_docs()), process_gate('finish', {**p, 'guide': 'https://h/g'}))
        CFG['steps']['policy']['precheck'] = {'LOOP': 'off'}
        lo = process_gate('finish', {**p, 'guide': 'https://h/g'})
        expect('docs.testingDocs human: no AI doc required or linked; precheck.LOOP off: finish needs no loop PASS',
               hu[0] == ['testing-doc'] and 'local test loop' in hu[1][1] and lo[0])
        st0, CFG['docs'] = CFG.get('steps'), {}   # owner 2026-12-16: each docs step switched off alone (steps.docs.*)
        CFG['steps'] = {'docs': {'testing-doc': 'off', 'testing-ai': 'off'}, 'policy': {'precheck': {'LOOP': 'off'}, 'merge': 'block', 'gates': {'merge': 'builtin:testingDocs'}}}
        doc_gate = lambda gt: '' if gate_how(gt) != 'builtin:testingDocs' or not need_docs() else gate_mode(gt).replace('off', '')   # an inline doc gap refuses?
        off = (sorted(need_docs()), doc_gate('merge'), process_gate('finish', p)[0])
        CFG['steps']['docs'] = {'testing-ai': 'off'}
        dg = [doc_gate('merge')] + [(CFG['steps']['policy'].update(merge=m), doc_gate('merge'))[1] for m in ('warn', 'off')]
        gf = [(CFG.update(steps={'dev': {'gate': {'merge': m}}}), gate_fail('merge', 'why'))[1] for m in ('block', 'warn', 'off')]
        CFG['steps'] = {'dev': {'mr': 'off'}}
        try:
            mr_create('W', 'feat: x', '## Summary\nx')
            mo = ''
        except SystemExit as e:
            mo = str(e)
        CFG['steps'] = st0
        expect('steps.docs testing-doc + testing-ai off: no doc required, no doc gate, finish passes; one doc on: merge gate block / warn / off;'
               ' steps.dev.gate.merge block refuses, warn / off pass; steps.dev.mr off: mr creates nothing',
               off == ([], '', True) and dg == ['block', 'warn', ''] and gf == ['why', '', ''] and 'steps.dev.mr off' in mo)
        CFG['tracker'] = {'statuses': {'promoted': None, 'inTest': 'deployed'}}
        st = statuses()
        expect('statuses: one source (vocab.json) per key overridden; null = off ([]); a name = a list',
               st['promoted'] == [] and st['inTest'] == ['deployed'] and st['closed'] == ['closed', 'complete', 'done'])
        CFG['tracker'] = {}; g['TRACKER_TYPE'], g['TAG'] = 'jira', ''
        j = (task_of_branch('feature/SHOP-42-cart'), task_of_branch('feature/cart'), task_link())
        g['TRACKER_TYPE'] = 'azure'
        a = (task_of_branch('feature/1234-cart'), task_of_branch('AB#77 fix'))
        CFG['tracker'] = {'branchRx': r'(?<id>TCK\d+)'}
        c = task_of_branch('x/TCK9-y')
        expect(f'branch ids: jira from the vendor idPattern, azure branchRx, tracker.branchRx wins ({j}, {a}, {c})',
               j == ('SHOP-42', '', '/browse/') and a == ('1234', '77') and c == 'TCK9')
        CFG['tracker'], CFG['naming'] = {'kindPrefixes': {'bug': '[Defect]'}}, {'branchTypes': {'fix': 'b'}}
        b = bug_fix_rx()
        expect('bug fix: naming.branchTypes.fix + the bug kind prefix', bool(b.search('b/x')) and bool(b.search('bugfix/x')) and not b.search('fix/x') and bool(b.search('[Defect] y')))
        CFG.pop('naming'); CFG['tracker'] = {}
        b = bug_fix_rx()
        expect('bug fix: no branch type -> fix/ or bugfix/', bool(b.search('fix/x')) and bool(b.search('bugfix/x')) and bool(b.search('[Bug] y')))
    finally:
        CFG.clear(); CFG.update(cfg0); g.update(keep)


def _precheck_selftest(expect):
    """UI files under a non-ASCII path; precheck --spec as a BOM file or inline JSON; list repos in the area split."""
    g, td = globals(), tempfile.mkdtemp()   # arch-ok: runs in devtools.py, whose kitbag import puts tempfile under <runtime>/tmp
    keep = {k: g[k] for k in ('mr_spec_title', 'render_mr_body', 'target_of')}
    try:
        git = lambda *a: subprocess.run(['git', '-C', td, '-c', 'user.name=t', '-c', 'user.email=t@t', *a], capture_output=True)
        git('init', '-q'); git('commit', '-q', '--allow-empty', '-m', 'i'); git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        os.makedirs(os.path.join(td, 'src')); open(os.path.join(td, 'src', 'über.html'), 'w').close()
        git('add', '.'); git('commit', '-q', '-m', 'ui')
        expect('mr UI line: a UI file under a non-ASCII path is found (core.quotepath off)', _ui_line_missing(td, 'main', 'body') == ['src/über.html'])
        mt = area_gaps.__globals__['mr_targets']   # the precheck plugin's
        g.update(mr_spec_title=lambda s: s['title'], render_mr_body=lambda s: 'b', target_of=lambda w: 'main')
        sf = os.path.join(td, 'mr.json')
        with open(sf, 'w', encoding='utf-8-sig') as fh:
            fh.write('{"title": "fix: x"}')
        rows = [mt('T1', [], td, s)[0][:2] for s in (sf, ' {"title": "fix: x"}')]
        expect('precheck --spec: a BOM file and inline JSON both load (as mr --spec)', rows == [('spec mr.json', 'fix: x'), ('spec inline', 'fix: x')])
        ag = {'agents': [{'id': 'web-a', 'repos': ['web'], 'paths': ['src/a/*']}, {'id': 'web-b', 'repos': ['web', 'api'], 'paths': ['src/a/x.ts']}]}
        expect('area split: list repos sharing one repo and a path glob are one area', any('share src/a/*' in x for x in area_gaps(ag)))
        br = lambda *ps, **k: {'agents': [{'id': i, 'repos': ['web'], 'paths': [p], 'task': t} for i, t, p in zip('xy', ('T1', 'T2'), ps)], **k}
        grp = area_gaps.__globals__['group_areas']
        expect('area split: {a,b} in a path stands for each name in it; overlaps can name such a glob',
               [bool(area_gaps(br(*c))) for c in (('src/{a,b}/**', 'src/b/x.ts'), ('src/{a,b}/m.ts', 'src/b/*'), ('src/{a,b}/**', 'src/c/**'))] == [True, True, False]
               and area_gaps(br('src/{a,b}/**', 'src/b/x.ts', overlaps='src/{a,b}/**, one line')) == []
               and [len(grp(br('src/{a,b}/**', p))['agents']) for p in ('src/b/x.ts', 'src/c/**')] == [1, 2])
    finally:
        g.update(keep); shutil.rmtree(td, ignore_errors=True)


def _publish_selftest(expect, refused):
    """publish by key, the local-loop gate, both doc shapes, a QA run filling the AI doc, the links block, finish, MR reuse,
    evidence folder reuse (markdown type, stubbed tracker and host)."""
    g, tmp = globals(), tempfile.mkdtemp()   # arch-ok: runs in devtools.py, whose kitbag import puts tempfile under <runtime>/tmp
    saved = {k: g[k] for k in ('REPORT_TYPE', 'kit_path', '_tracker', 'task', 'PROSE_OK', 'remote', '_run', '_host', 'CFG')}
    w = lambda p, t: open(p, 'w', encoding='utf-8').write(t) and p

    def kp(n, create=False):
        p = os.path.join(tmp, n); os.makedirs(p, exist_ok=True); return p
    try:
        g.update(REPORT_TYPE='markdown', kit_path=kp, PROSE_OK='selftest', CFG={**CFG, 'qa': {}})
        doc = ('# Testing: X\n|  |  |\n|---|---|\n| Environment | staging |\n| Logins | planner role |\n| Test data | none |\n## What changed\nThe list sorts by date.\n## Before you start / Feature switches\nSet first:\n| Setting | Where | Value |\n'
               '|---|---|---|\n| sort | Settings | on |\n## Checks\nList screen:\n| # | Steps | Expected | Result | Evidence |\n|---|---|---|---|---|\n'
               '| T1 | 1. Menu > List > All tab. | Newest first. | | |\n'
               '## Out of scope\n| Item | Why |\n|---|---|\n| Email | qa.outOfScope |\n## Result (testers)\nAll pass -> close.\n')
        ait = '| # | Type | Steps / API call + payload | Expected | Result | Evidence |\n|---|---|---|---|---|---|\n'
        rt = 'Rounds:\n| Round | Date | Cases run | Result | Bugs found | Fix commit | Retest |\n|---|---|---|---|---|---|---|\n'
        aidoc = ('# Testing doc (AI): X\nCases:\n' + ait + '| A1 | positive | GET /list | 200, newest first | | |\n'
                 '| A2 | negative | GET /list as viewer | 403 | | |\n| A3 | edge | GET /list, no rows | 200, [] | | |\n'
                 + rt + '| 1 | 2026-10-29 | A1-A3 | 2 PASS, 1 FAIL | A3: 500 | abc123 | round 2 |\n')
        human, ai = w(os.path.join(tmp, 'h.md'), doc), w(os.path.join(tmp, 'a.md'), aidoc)
        tf = os.path.join(KIT_DIR, 'skills/crafty/references/templates.md')
        if os.path.isfile(tf):   # a full kit (a test kit may copy scripts only)
            cs = {'title': 'X', 'checks': [{'id': 'T1', 'steps': 's', 'expected': 'e'}], 'cases': [{'id': 'A1', 'type': 'negative', 'steps': 's', 'expected': 'e'}]}
            ra, rh = render_cases(cs, 'ai'), render_cases(cs, 'human')
            expect('cases render: the AI doc has negative rows, its case and Rounds tables; the human doc positive checks only',
                   '| negative |' in ra and AI_TABLE.search(ra) and ROUNDS_TABLE.search(ra) and CHECKS_TABLE.search(rh) and 'negative' not in rh.lower())
            dv = 'https://drive.google.com/file/d/1Ab/view?usp=drivesdk'
            expect('cases evidence: links named by type (json, screenshot, log), never a URL segment such as "view"; an image URL inline',
                   _ev('A1', [f'A1_resp.json={dv}', f'A1_list.png={dv}', 'https://x/run.log', 'https://x/a.png', dv, 'curl 200', '[s](https://x/a?u=https://y/z)'])
                   == f'[json]({dv}) · [screenshot]({dv}) · [log](https://x/run.log) · ![A1](https://x/a.png) · [file]({dv}) · curl 200 · [s](https://x/a?u=https://y/z)')
            long_cell = doc.replace('Newest first.', ' '.join(['word'] * 30) + '.')
            expect('prose: a table doc passes (cell words, no table-syntax findings); a 30-word cell sentence is a finding',
                   not prose('testing-doc', doc) and any('30 words' in f for f in prose('testing-doc', long_cell)))
            if os.path.exists(os.path.join(KIT_DIR, 'skills/crafty/references/templates.md')):
                expect('prose: a missing kitbag.py path falls back in-process (4 Risks bullets still a finding; Links has its own cap 9)',
                       any('Risks: 4 bullets' in f for f in prose('mr-body', '## Risks\n' + '- x\n' * 4, tool=os.path.join(KIT_DIR, 'no-such-kitbag.py')))
                       and not any('Links' in f and 'bullets' in f for f in prose('mr-body', '## Links\n' + '- x\n' * 9)))
            with contextlib.redirect_stderr(io.StringIO()) as pg_err:
                g['PROSE_OK'] = ''; refused('prose_gate: the refusal names the kind\'s format and limits (mr-title)', lambda: prose_gate('mr-title', 'x' * 200), 'limits 1l 90ch'); g['PROSE_OK'] = 'selftest'
            expect('prose_gate: a refusal prints the rendered text it checked', 'mr-title as checked (1 words, 200 chars):\n' + 'x' * 200 in pg_err.getvalue())
        h = md_to_html(doc.replace('| | |\n', '| PASS | ![T1: list](https://img/1.png "900") |\n').replace('1. Menu > List > All tab.', 'Run `tool check -Step test -Tests ALongClassNameSmokeTest`')
                       + '```\n{"a": 1}\n```\n')
        th = re.findall(r'<th style="([^"]*)"><b>([^<]*)</b></th>', h)
        expect('md_to_html (the gdocs upload): tables stay HTML tables, header bold + shaded, widths by role (# 5, Steps 40, Expected 25,'
               ' Result 10, Evidence 20), cells padded and top-aligned, images inline and fit to the cell (human Evidence 112 px)',
               [(n, re.search(r'width:([\d.]+)%', s)[1]) for s, n in th[5:10]] == [('#', '5.0'), ('Steps', '40.0'), ('Expected', '25.0'), ('Result', '10.0'), ('Evidence', '20.0')]
               and all(HEAD_CSS in s for s, _ in th) and re.search(rf'<td data-l="[^"]*" style="{CELL_CSS}"><p><img src="https://img/1.png" width="112"', h) and '| T1 |' not in h)
        d1, d2 = 'https://drive.google.com/uc?export=view&id=1Ab-C', 'https://drive.google.com/uc?export=view&id=2De_F'
        ha = md_to_html(ait.split('\n')[0] + '\n|---|---|---|---|---|---|\n' + f'| A1 | positive | GET /x | 200 | PASS | ![A1: list]({d1} "600")<br>![A1: zoom]({d2}) |\n')
        hq = md_to_html(f'| Check | Result | Observed | Evidence |\n|---|---|---|---|\n| T1 | PASS | ok | ![T1: phone]({d1} "260") |\n')
        imgs = re.findall(r'<img src="([^"]+)" width="(\d+)"><br><i>([^<]*)</i><br><a href="([^"]+)"[^>]*>open full</a>', ha)
        expect('md_to_html: a cell image fits its column (AI Evidence 100 px, QA report 118 px, a smaller asked width kept, outside a table'
               ' 600), images stack in one cell, each with an "open full" link to its Drive /file/d/<id>/view',
               [(w, c, l) for _, w, c, l in imgs] == [('100', 'A1: list', 'https://drive.google.com/file/d/1Ab-C/view'), ('100', 'A1: zoom', 'https://drive.google.com/file/d/2De_F/view')]
               and 'width="118"' in hq and 'width="40"' in md_to_html('| a | b |\n|---|---|\n| x | ![s](https://x/s.png "40") |\n')
               and 'width="600"' in md_to_html(f'![s]({d1})') and 'open full' not in md_to_html(f'![s]({d1})')
               and full_link('https://x/s.png') == 'https://x/s.png' and full_link('https://drive.google.com/file/d/9Z/view?usp=x') == 'https://drive.google.com/file/d/9Z/view')
        expect('md_to_html: backtick spans and fenced blocks are monospace on grey; text outside them stays plain; an unknown table'
               ' gets no widths, an AI table sums to 100',
               f'Run <span style="{CODE_CSS}">tool check -Step test -Tests ALongClassNameSmokeTest</span>' in h and f'<pre style="{CODE_CSS}">{{&quot;a&quot;: 1}}</pre>' in h
               and h.count(CODE_CSS) == 2 and f'<span style="{CODE_CSS}">src/**/a/**</span>' in md_to_html('`src/**/a/**`') and col_widths(['Name', 'Owner']) is None and round(sum(col_widths(_cells(ait.split('\n')[0]))), 1) == 100.0)
        refused('testing-doc: local screenshots or results in the human doc -> refused', lambda: publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'hi.md'), doc.replace('| | |\n', '| PASS | |\n'))), 'evidence or results')
        goals = w(os.path.join(tmp, 'g.md'), '# Testing goals: T9 X\n## Goals (what must be true)\n| G1 |\n')
        refused('testing-doc: no "| # | Steps | Expected | Result | Evidence |" table -> refused', lambda: publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'h0.md'), '# Testing: X\n## Checks\n### T1 — s\n')), 'no case table')
        refused('testing-doc: a negative row -> refused (human = positive cases)', lambda: publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'hn.md'), doc.replace('| T1 |', '| T1 | negative |'))), 'negative row')
        refused('testing-ai: no negative row -> refused', lambda: publish('T9:testing-ai', 'X', w(os.path.join(tmp, 'a0.md'), aidoc.replace('negative', 'positive'))), 'no negative row')
        row = lambda i, s, r, e='[j](https://j)': f'| {i} | positive | {s} | ok | {r} | {e} |\n'
        cg = lambda rows, hm=None, tm='': case_gaps('# AI\n' + ait + ''.join(rows), hm, tm)
        refused('testing-ai: a non-FAIL row waived as pre-existing -> refused', lambda: publish('T9:testing-ai', 'X', w(os.path.join(tmp, 'ap.md'), aidoc.replace('| A3 | edge | GET /list, no rows | 200, [] | | |', '| A3 | edge | GET /list, no rows | 200, [] | PASS (pre-existing overlap) | [j](https://j) |'))), 'waive a failure as pre-existing')
        expect('case_gaps: "pre-existing records" and a FAIL row naming a pre-existing bug are no waiver',
               not cg([row('A1', 's', 'PASS', 'pre-existing records kept [j](https://j)'), row('A2', 's', 'FAIL pre-existing bug'), row('A3', 's', 'PASS: pre-existing tenant kept')]))
        g['CFG'] = {**CFG, 'qa': {'notLocal': [{'name': 'help service', 'match': r'/help\b'}], 'matrix': {'viewports': ['1280x720', '1920x1080'], 'fontScales': [2]}}}
        expect('case_gaps: a qa.notLocal PASS -> NOT_TESTED_LOCAL; UI evidence needs each qa.matrix value on a "Matrix:" line',
               [x.split(' ')[1] for x in cg([row('A1', 'GET /help', 'PASS'), row('A2', 'GET /help', 'NOT_TESTED_LOCAL: stub'), row('A3', 's', 'PASS', '![a](https://i/a.png)'), 'Matrix: 1280x720, 2\n'])]
               == ['A1', 'cases'] and all(x in cg([row('A3', 's', 'PASS', '![a](https://i/a.png)')])[0] for x in ('1920x1080', 'case(s) A3', '"Matrix: 1280x720, 1920x1080, f2"')) and not cg([row('A3', 's', 'PASS', '![a](https://i/a.png)'), 'Matrix: 1280x720, 1920x1080, 2\n']))
        g['CFG'] = {**CFG, 'qa': {}}
        hm2 = doc.replace('| T1 | 1. Menu > List > All tab. | Newest first. | | |\n', '| T1 | 1. Menu > List > All tab. | Newest first. | | |\n| T2 | 2. Sort. | Oldest first. | | |\n')
        expect('case_gaps: each human check needs an AI row that ran it; a NOT_TESTED_LOCAL row a human check',
               [x.split(' ')[:3] for x in cg([row('A1 (T1)', 's', 'PASS'), row('A2', 's', 'NOT_TESTED_LOCAL')], hm2)] == [['human', 'check(s)', 'T2'], ['row(s)', 'A2', 'are']]
               and not cg([row('A1 (T1)', 's', 'PASS'), row('A2 (T2)', 's', '**NOT_TESTED_LOCAL**')], hm2))
        q = 'The icon must be very prominent; help answers in under 10 s.'
        expect('case_gaps: a stated quality ("prominent", "under 10 s") needs a case measuring it with a threshold',
               "'10', 'prominent'" in cg([row('A1', 'icon is prominent', 'PASS')], None, q)[0]
               and not cg([row('Q1', 'icon contrast (prominent): ratio >= 3', 'PASS'), row('Q2', 'help p95 of 5 runs <= 10 s', 'PASS')], None, q))
        expect('case_gaps: no quality in "quick fix, slow query log, in contrast, responsive layout"; "must load faster" -> "fast"',
               not cg([], None, 'A quick fix of the slow query log, in contrast to v1, for a responsive layout bug.')
               and "'fast'" in cg([], None, 'The list must load faster.')[0] and not cg([row('Q1', 'fast: p95 <= 2 s', 'PASS')], None, 'The list must load faster.'))
        g['CFG'] = {**CFG, 'qa': {'matrix': {'viewports': ['1280x720', '1920x1080'], 'fontScales': [2], 'themes': ['High contrast']}}}
        expect('case_gaps: the "Matrix:" line may list matrix() tags (1280x720_f2_high-contrast)',
               not cg([row('A3', 's', 'PASS', '![a](https://i/a.png)'), 'Matrix: 1280x720_f2_high-contrast, 1920x1080_f2_high-contrast\n']))
        mxs = w(os.path.join(tmp, 'mx.json'), json.dumps({'title': 'm', 'cases': [{'id': 'A1', 'type': 'positive', 'steps': 's', 'expected': 'e', 'result': 'PASS',
                'evidence': ['s.png=https://i/s.png']}, {'id': 'A2', 'type': 'negative', 'steps': 's', 'expected': 'e'}]}))
        with contextlib.redirect_stderr(io.StringIO()) as fe, contextlib.redirect_stdout(io.StringIO()):
            cases_cmd(['add', 'T78', mxs])
            cases_cmd(['drop', 'T78', 'A2'])
        dropped = (state_read(task_file('T78')) or {})
        expect('cases drop: a copied row leaves the spec, logged in "cleared"', [k['id'] for k in dropped['cases']['cases']] == ['A1'] and dropped['cleared'][-1]['id'] == 'A2')
        task_index('T78', lambda x: x.pop('cases', None))
        sr0, g['spec_rec'] = spec_rec, lambda k: {'key': 'T78:spec', 'tasks': ['T78', 'T77'], 'data': {'rules': [{'id': 'S1'}, {'id': 'S2'}, {'id': 'S3'}]}}
        task_index('T77', lambda x: x.update(specIds=['S2'], cases={'cases': [{'id': 'B1', 'spec': 'S3'}]}))
        expect('spec trace: a shared spec\'s linked task proves its own S-ids, a sibling\'s case covers one', spec_trace_gaps('T78') == ['S1'])
        od0, g['_owner_decision'] = _owner_decision, lambda i: i == 'dec-1'
        sg = lambda **k: spec_rule_gaps('T78', {'specRulesOn': True, **k})
        okr = [{'id': 'S1', 'state': 'as-written', 'where': 'a.py:3'}, {'id': 'S3', 'state': 'different', 'decision': 'dec-1'}]
        expect('spec rules: a rule missing from the list, a different / missing one without a decision and an as-written one without file:line are gaps; a doc born before the gate is not judged',
               [x[:12] for x in sg(specRules=[okr[0]])] == ['spec rule S3'] and sg(specRules=okr) == [] and len(sg(specRules=[{'id': 'S1', 'state': 'missing'}, okr[1]])) == 1
               and len(sg(specRules=[{'id': 'S1', 'state': 'as-written'}, okr[1]])) == 1 and spec_rule_gaps('T78', {}) == [])
        g['_owner_decision'] = od0
        expect('spec rules: an invented decision id is no owner decision', 'no answered owner decision' in ' '.join(spec_rule_gaps('T78', {'specRulesOn': True, 'specRules': okr})))
        import _kit.status as kst
        rj0, dd = kst.read_json_files, lambda i, **k: {'id': i, 'status': 'answered', 'task': 'T78', 'answer': 'a', 'by': 'owner', 'answeredAt': '2026-12-14', 'ask': 'Show the total?', **k}
        kst.read_json_files = lambda *a: [dd('d-gap'), dd('d-named'), dd('d-no', noSpecChange='x'), dd('d-waive', ask='Waive the local loop?'), dd('d-other', ask='Merge it?', gate='other'),
                                         dd('d-crew', by='kitty'), dd('d-old', supersedes=[]), dd('d-new', supersedes=['d-old']), dd('d-early', answeredAt='2026-01-01')]
        g['spec_rec'] = lambda k: {'key': 'T78:spec', 'tasks': ['T78'], 'data': {'rules': []}, 'log': [{'date': '2026-12-01', 'what': 'first version, d-named: total'}]}
        gaps = ' '.join(spec_decision_gaps('T78'))
        kst.read_json_files = rj0
        expect('spec decisions: an answered owner decision no change line names is open; named, nospec, waiver, crew, superseded and pre-spec ones are not',
               all(f'decision {i} ' in gaps for i in ('d-gap', 'd-other', 'd-new')) and not any(f'decision {i} ' in gaps for i in ('d-named', 'd-no', 'd-waive', 'd-crew', 'd-old', 'd-early')))
        g['spec_rec'] = lambda k: {'key': 'T78:spec', 'tasks': ['T78'], 'data': {'rules': [{'id': 'S1'}]}}
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            cases_cmd(['add', 'T78', mxs])
        born = (state_read(task_file('T78')) or {}).get('cases', {}).get('specRulesOn')
        task_index('T78', lambda x: x['cases'].pop('specRulesOn', None))
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            cases_cmd(['add', 'T78', mxs])
        expect('cases add: a goals doc born with a spec is gated (specRulesOn); one that already had cases is not', born is True and not (state_read(task_file('T78')) or {}).get('cases', {}).get('specRulesOn'))
        task_index('T78', lambda x: x.pop('cases', None))
        g['spec_rec'] = sr0
        task_index('T77', lambda x: [x.pop(k, None) for k in ('specIds', 'cases')])
        expect('cases add: a UI case without each qa.matrix value warns at once, not first at finish', 'WARN cases T78: UI cases miss qa.matrix value(s) 1280x720' in fe.getvalue())
        ev1, ev2 = w(os.path.join(tmp, 'ev.json'), json.dumps({'request': {'body': {'login': 'qa', 'newPassword': 'Pw-1234567'}}, 'mail': 'a@b.example'})), w(os.path.join(tmp, 'ev.txt'), 'password=Pw-1234567&x=1')
        with contextlib.redirect_stderr(io.StringIO()):
            redact_files([ev1, ev2, os.path.join(tmp, 'none.json')])
        expect('evidence upload: secret JSON keys and password=... text are redacted in place, other values (an email) stay',
               json.loads(open(ev1, encoding='utf-8').read()) == {'request': {'body': {'login': 'qa', 'newPassword': '[redacted]'}}, 'mail': 'a@b.example'} and 'Pw-1234567' not in open(ev2, encoding='utf-8').read())
        with contextlib.redirect_stderr(io.StringIO()) as fe:
            refused('doc --key: the first publish of a task doc needs a fresh prior', lambda: doc_prior('T79:testing-ai'), 'run crafty.py prior -Task T79')
            _pub_update('T79:testing-ai', url='https://x/d79'); doc_prior('T79:testing-ai')
        expect('doc --key: the task\'s own published doc updates in place (no prior gate)', 'updates its published doc in place' in fe.getvalue())
        g['CFG'] = {**CFG, 'qa': {'notLocal': [{'name': 'help service', 'match': r'/help\b'}], 'matrix': {'viewports': ['1280x720']}}}
        legacy = ('# AI\n' + ait + row('L1', 'GET /help', 'PASS', '`test_help`') + '| L2 | negative | s | ok | PASS | ![a](https://i/a.png) |\n'
                  + rt + '| 1 | 2026-11-01 | L1-L2 | 2 PASS | | | |\n')
        _pub_write('TS:testing-ai', {'key': 'TS:testing-ai', 'title': 'X', 'rounds': [{'at': '2026-11-01 10:00', 'seq': 1.0, 'label': '', 'ext': '.md', 'body': legacy}], 'runs': []})
        mine = lambda r: w(os.path.join(tmp, 'sh.md'), legacy.replace('Rounds:', r + 'Rounds:').replace('| 2 PASS | | | |\n', '| 2 PASS | | | |\n| 2 | 2026-11-05 | P1 | 1 PASS | | | |\n'))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ok = publish('TS:testing-ai', 'X', mine(row('P1', 'GET /list', 'PASS')))
        expect('testing-ai: a shared doc whose earlier rows (any agent) lack evidence, PASS on qa.notLocal or miss qa.matrix accepts a'
               ' new compliant round; earlier rows only WARN', ok and 'WARN TS:testing-ai: 1 earlier row(s) lack an Evidence link (L1)' in err.getvalue()
               and 'PASS on help service' in err.getvalue() and 'qa.matrix' in err.getvalue())
        refused('testing-ai: a new row without an Evidence link on a shared doc -> refused', lambda: publish('TS:testing-ai', 'X', mine(row('P2', 'GET /x', 'PASS', 'test_x'))), 'P2 have a Result but no Evidence link')
        refused('testing-ai: a new qa.notLocal PASS on a shared doc -> refused', lambda: publish('TS:testing-ai', 'X', mine(row('P3', 'GET /help', 'PASS'))), 'row(s) P3 PASS on help service')
        hm3 = doc.replace('| T1 | 1. Menu > List > All tab. | Newest first. | | |\n', '| T1 | 1. Menu > List > All tab. | Newest first. | | |\n| T2 | 2. Sort. | Oldest first. | | |\n')
        with contextlib.redirect_stderr(io.StringIO()):
            hg = [case_gaps('# AI\n' + ait + row('P1 (T2)', 's', 'PASS'), hm, '', (), 'x', [doc]) for hm in (hm3, hm3.replace('| T2 | 2. Sort.', '| T2 | 2. Sort first.'))]
        expect('case_gaps: an earlier human check (another agent\'s, T1) no AI row ran only WARNs; a new or changed one no row ran fails',
               not hg[0] and not hg[1] and case_gaps('# AI\n' + ait + row('P1', 's', 'PASS'), hm3, '', (), 'x', [doc])[0].startswith('human check(s) T2 have'))
        expect('case_gaps: a new human check another wave agent owns (skip) = WAIT, no gap',
               not [g for g in case_gaps('# AI\n' + ait + row('P1', 's', 'PASS'), hm3, '', (), 'x', [doc], skip={'T2'}) if 'T2' in g])
        refused('testing-ai: a new UI row missing qa.matrix on a shared doc -> refused',lambda: publish('TS:testing-ai', 'X', mine(row('P4', 's', 'PASS', '![b](https://i/b.png)'))), 'UI cases miss qa.matrix')
        g['CFG'] = {**CFG, 'qa': {}}
        os.makedirs(os.path.join(kp('agents'), 'd1'))
        loop = lambda ev: w(os.path.join(kp('agents'), 'd1', 'resume.json'), json.dumps({'steps': [{'step': 'loop', 'item': 'T9', 'evidence': ev, 'at': '2026-10-29T10:00:00'}]}))
        refused('testing-doc: refused without a local loop PASS', lambda: publish('T9:testing-doc', 'X', human), 'not recorded')
        loop('round 1 FAIL G2')
        refused('testing-doc: refused while the loop is FAIL', lambda: publish('T9:testing-doc', 'X', human), 'round 1 FAIL')
        ua = publish('T9:testing-ai', 'X', ai, label='loop round 1')
        expect('testing-ai: the loop record publishes during the loop (no PASS needed)', bool(ua))
        loop('round 2 PASS')
        refused('goals.md is never published (human or AI key)', lambda: publish('T9:testing-ai', 'X', goals), 'never published')
        u1 = publish('T9:testing-doc', 'X', human)
        u2 = publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'h2.md'), doc.replace('| T1 |', '| T2 |')))
        publish('T9:testing-doc', 'X', os.path.join(tmp, 'h2.md'))
        body = open(u2, encoding='utf-8').read()
        expect('human doc round 2: same doc, newest on top, untested round 1 a "Replaced drafts (not tested)" date; identical republish: no round',
               u1 == u2 and body.index('| T2 |') < body.index(f'Replaced drafts (not tested): {time.strftime("%Y-%m-%d")}') and '| T1 |' not in body
               and '## Round' not in body and len(_pub_read('T9:testing-doc')['rounds']) == 2 and _pub_read('T9:testing-doc')['url'] == u1)
        ix = state_read(os.path.join(kp('tasks'), 'T9.json')) or {}
        expect('publish by key: the task index points at the doc (docs.testing-doc, schemaVersion 1)', ix.get('docs', {}).get('testing-doc', {}).get('url') == u1 and ix.get('schemaVersion') == 1)
        refused('testing-ai: no Rounds table -> refused', lambda: publish('T9:testing-ai', 'X', w(os.path.join(tmp, 'a1.md'), aidoc.split('Rounds:')[0])), 'no Rounds table')
        refused('testing-ai: a round that drops an earlier Rounds row -> refused', lambda: publish('T9:testing-ai', 'X', w(os.path.join(tmp, 'a3.md'), aidoc.replace('| 1 | 2026-10-29', '| 2 | 2026-10-30'))), 'dropped Rounds row(s) 1')
        a2 = aidoc.replace('| A1 | positive | GET /list | 200, newest first | |', '| A1 (T1) | positive | GET /list | 200, newest first | PASS | [json](https://d/a1)') + '| 2 | 2026-10-30 | A1-A3 | 3 PASS | none | def456 | A3 PASS |\n'
        for ev in ('test_router.py "help patterns are narrow"', 'same'):
            refused(f'testing-ai: a PASS row whose Evidence is {ev!r} (no link, no inline image) -> refused', lambda: publish('T9:testing-ai', 'X', w(os.path.join(tmp, 'ab.md'), a2.replace('[json](https://d/a1)', ev))), 'A1 (T1) have a Result but no Evidence link')
        a2p = w(os.path.join(tmp, 'a2.md'), a2); ua2 = publish('T9:testing-ai', 'X', a2p, label='loop round 2', mode='replace')
        ab = open(ua2, encoding='utf-8').read()
        expect('testing-ai: round 2 updates the same doc, round 1 kept whole below (its rows, its Rounds row); --mode replace ignored',
               ua2 == ua and ab.index('| 2 | 2026-10-30') < ab.index('## Round 1') < ab.rindex('| A1 | positive | GET /list | 200, newest first | | |') and ab.count('| 1 | 2026-10-29') == 2)
        rep = w(os.path.join(tmp, 'r.md'), '# QA\n## Results\n| Check | Result | Observed | Evidence |\n|---|---|---|---|\n| T2 | PASS | ok | |\n')
        expect('the human doc starts with Result / Evidence empty', _table_rows(open(u2, encoding='utf-8').read())[0][0] == ('T2', '', ''))
        pt = _table_rows('| # | Steps | Result | Evidence |\n|---|---|---|---|\n| A1 | a \\| b | PASS | |', {'A1': {'result': 'PASS', 'evidence': 'x|y'}})
        expect('a \\| in a cell: the row is still read, a filled x|y too, the HTML shows |', pt[0] == [('A1', 'PASS', '')] and _table_rows(pt[1])[0] == [('A1', 'PASS', 'x\\|y')] and 'a | b</td>' in md_to_html(pt[1]))
        nh = '| ' + ' | '.join(HUMAN_HEAD) + ' |\n|---|---|---|---|---|---|\n| T1 | Click Save | Saved shown | | | |'
        nf = _table_rows(nh, {'T1': {'result': 'PASS', 'evidence': '![T1: saved](https://img/t1.png)<br>`POST -> 200` [Resp](https://f/t1)'}})
        expect('human doc (UI form): a run fills Screenshot with the images, Extra evidence with the rest; rows read back',
               nf[1].endswith('| T1 | Click Save | Saved shown | ![T1: saved](https://img/t1.png) | `POST -> 200` [Resp](https://f/t1) | PASS |')
               and _table_rows(nf[1])[0] == [('T1', 'PASS', '![T1: saved](https://img/t1.png) `POST -> 200` [Resp](https://f/t1)')] and CHECKS_TABLE.search(nh)
               and col_widths(HUMAN_HEAD) and 0 not in col_widths(HUMAN_HEAD) and col_widths(HUMAN_HEAD)[3] >= 25)
        nm = _table_rows(nh, {'T1': {'result': 'PASS (V1, V2)', 'evidence': '**V1** PASS: ![V1: a](https://img/a.png)<br>**V2** PASS: ![V2: b](https://img/b.png) [Resp](https://f/v2)'}})[1]
        expect('human doc (UI form): checks sharing a row keep their labels in Screenshot; Extra evidence holds no bare label',
               '| **V1** PASS: ![V1: a](https://img/a.png)<br>**V2** PASS: ![V2: b](https://img/b.png) | **V2** PASS: [Resp](https://f/v2) |' in nm)
        expect('API_WORDS: endpoint calls and API tools caught; screen wording (DELETE button, HTTP 404 page, webhook field, Send request) passes',
               all(API_WORDS.search(x) for x in ('GET /orders', 'Send a POST request', 'call the API', 'curl -X', 'open /api/x', 'in Postman'))
               and not any(API_WORDS.search(x) for x in ('Click DELETE / ARCHIVE', 'Page shows HTTP 404', 'Enter the webhook endpoint URL', 'Click Send request')))
        refused('testing-doc: a row naming an endpoint -> refused (human checks run from the UI)', lambda: publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'hapi.md'),
                doc.replace('1. Menu > List > All tab.', 'POST /api/list with a payload'))), 'API call or endpoint')
        hq = lambda n, a, b: w(os.path.join(tmp, f'hq{n}.md'), doc.replace(a, b))
        refused('testing-doc quality: an empty header cell -> refused', lambda: publish('T9:testing-doc', 'X', hq(1, '| Logins | planner role |', '| Logins |  |')), 'header cell(s) Logins empty')
        refused('testing-doc quality: step 1 with no Menu > Screen path -> refused', lambda: publish('T9:testing-doc', 'X', hq(2, '1. Menu > List > All tab.', '1. Open the list.')), 'T1: step 1 is no path')
        data_row = '1. Menu > List > All tab. 2. Open a list with two rows.'
        refused('testing-doc quality: a check that needs data, no numbered creation steps -> refused', lambda: publish('T9:testing-doc', 'X', hq(3, '1. Menu > List > All tab.', data_row)), 'no numbered steps creating it')
        uf0, keep_q, keep_mt, lw0 = g['ui_facts'], g['QUALITY_OK'], (g['task_link'], g['_mr_task']), g['_loop_waived']
        try:
            g['ui_facts'] = lambda t: {'ui': ['list.html'], 'has': lambda lb: lb != 'Ghost'}
            refused('testing-doc quality: a label no changed UI file or app text holds -> refused', lambda: publish('T9:testing-doc', 'X', hq(4, 'Newest first.', 'the Ghost column shows')), "T1 'Ghost'")
            good = doc.replace('1. Menu > List > All tab.', data_row).replace('Set first:', '1. Menu > List: create a list with two rows\nSet first:')
            ai_ui = '# AI\nSetup: n/a\n' + ait + '| A1 (T1) | positive | GET /list | 200 | PASS | [j](https://j) |\n'
            g['_loop_waived'] = lambda t: False   # hermetic: no decide check child
            ai_wv = ai_ui + '| A2 (T1) | UI | waived, a person checks on staging | n/a | n/a | n/a |\n'
            wv_off = ai_doc_gaps(ai_wv, good, 'T9')
            g['_loop_waived'] = lambda t: True
            wv_on = [x.split(' ')[0] for x in ai_doc_gaps(ai_wv, good, 'T9')]
            wv_other = [x.split(' ')[0] for x in ai_doc_gaps(ai_ui + '| A3 (T1) | negative | POST /x waiverId=9 | 400 | PASS | n/a |\n', good, 'T9')]
            g['_loop_waived'] = lambda t: False
            expect('testing-doc quality: a doc with header cells, a path, numbered data steps and known labels passes; the AI doc of a UI change'
                   ' needs a UI case (a "UI | waived" row counts only when the loop is waived) and a Setup naming the data',
                   len(wv_off) == 2 and wv_on == ['the'] and wv_other == ['UI', 'the'] and not human_doc_gaps(good, (), 'T9') and [x.split(' ')[0] for x in ai_doc_gaps(ai_ui, good, 'T9')] == ['UI', 'the']
                   and not ai_doc_gaps(ai_ui.replace('Setup: n/a', 'Setup: list L-7').replace('[j](https://j)', '![A1](https://i/a.png)'), good, 'T9')
                   and not ai_doc_gaps(ai_ui.replace('Setup: n/a', 'Setup: none created; reused list L-7').replace('[j](https://j)', '![A1](https://i/a.png)'), good, 'T9'))
            g.update(task_link=lambda: 'tracker/t/', _mr_task=lambda *a: 'T9')
            mq = _merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'web_url': 'u'}, 'tracker/t/T9')
            expect('merge: a task MR whose published AI doc has no UI case for changed UI files -> NOT_MERGED (the finish gate on a doc --key route)',
                   'no UI case' in mq and mq.endswith('NOT_MERGED'))
            n_r = len(_pub_read('T9:testing-ai').get('rounds') or [])   # doc --quality-ok with the AI doc off (docs.testingDocs=human): recorded, merge reads it for that round only
            _pub_update('T9:testing-ai', qualityWaived='a person checks the labels on staging', waivedRounds=n_r)
            wq = _merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'web_url': 'u'}, 'tracker/t/T9')
            _pub_update('T9:testing-ai', waivedRounds=n_r - 1)
            nq = _merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'web_url': 'u'}, 'tracker/t/T9')
            _pub_update('T9:testing-ai', qualityWaived='', waivedRounds=0)
            expect('merge: a recorded --quality-ok (AI doc not published) passes its own round; a later round is judged again',
                   not wq.endswith('NOT_MERGED') and nq.endswith('NOT_MERGED'))
            g['QUALITY_OK'] = 'a person checks the labels on staging'
            with contextlib.redirect_stderr(io.StringIO()) as qe:
                _check_doc('testing-doc', 'T9', 'hq', doc.replace('| Logins | planner role |', '| Logins |  |'))
                _doc_url('T9', 'testing-doc', hq(6, '| Logins | planner role |', '| Logins |  |'), check=True)   # finish's pre-check: quiet
                qf = _finish_strict({'task': 'T9', 'guide': None, 'ai': None, 't': {}, 'ts': {}})
                pr, uq = _pub_read('T9:testing-doc'), publish('T9:testing-doc', 'X', hq(5, '| Logins | planner role |', '| Logins |  |'))
            expect('--quality-ok: the gaps are printed and logged, never silent; it never drops a required doc (finish without the AI doc refused)',
                   qe.getvalue().count('--quality-ok waives: header cell(s) Logins') == 2 and not qf[0] and 'no AI testing doc' in qf[1])   # _check_doc + publish; the pre-check is quiet
            expect('doc --quality-ok: the published doc ends with the waiver line; a human doc\'s waiver leaves the AI doc gate at merge',
                   f'{QUALITY_LINE} a person checks' in open(uq, encoding='utf-8').read() and _merge_docs({'title': 't'}, 'g/r', '5', lambda v, **a: {'web_url': 'u'}, 'tracker/t/T9').endswith('NOT_MERGED'))
            _pub_write('T9:testing-doc', pr)   # the rounds below start from round 2
        finally:
            g['ui_facts'], g['QUALITY_OK'], (g['task_link'], g['_mr_task']), g['_loop_waived'] = uf0, keep_q, keep_mt, lw0
        expect('cases render human: dataSteps -> numbered "Create the test data" steps under Before you start',
               '1. Menu > Orders: create an order' in render_cases({'title': 'x', 'checks': [{'id': 'T1', 'steps': 's', 'expected': 'e'}], 'dataSteps': ['Menu > Orders: create an order']}, 'human'))
        expect('cases spec: a human check naming an endpoint is a gap; a UI one with noUi is not',
               any('API call' in x for x in cases_gaps({'title': 'x', 'checks': [{'id': 'T1', 'steps': 'GET /orders', 'expected': '200'}]}))
               and not cases_gaps({'title': 'x', 'checks': [{'id': 'T1', 'steps': 'Open Job history', 'expected': 'a run at 02:00', 'noUi': 'nightly job'}]})
               and '**No UI trigger** (nightly job): Open Job history' in render_cases({'title': 'x', 'checks': [{'id': 'T1', 'steps': 'Open Job history', 'expected': 'e', 'noUi': 'nightly job'}]}, 'human'))
        cg0 = dict(CFG); CFG.update(process={'humanDocUiOnly': False, 'docs': [{'key': 'testing-doc', 'label': 'Human testing doc', 'columns': ['#', 'Steps', 'Expected', 'Result', 'Evidence']}]})
        try:
            hd = render_cases({'title': 'x', 'checks': [{'id': 'T1', 'steps': 'GET /orders', 'expected': '200'}]}, 'human')
            expect('process.docs[].columns + humanDocUiOnly false: the human table uses the columns, an API step is no gap',
                   '| # | Steps | Expected | Result | Evidence |' in hd and '| T1 | GET /orders | 200 |  |  |' in hd and not cases_gaps({'title': 'x', 'checks': [{'id': 'T1', 'steps': 'GET /orders', 'expected': '200'}]}))
        finally:
            CFG.clear(); CFG.update(cg0)
        ur = publish('T9:testing-doc', 'X', rep, label='stg', run={'T2': {'result': 'PASS', 'evidence': '![T2: list](https://img/s2.png)'}})
        hb = open(ur, encoding='utf-8').read()
        expect('env run: the human doc (same link) gets Result / Evidence from the deployed run and a dated "<env> run" section; no report doc',
               ur == u1 and '| T2 | 1. Menu > List > All tab. | Newest first. | PASS | ![T2: list](https://img/s2.png) |' in hb
               and hb.index('| T2 |') < hb.index('Replaced drafts') < hb.index('## stg run ') and '## Round' not in hb and not _pub_read('T9:qa-report'))
        ur2 = publish('T9:testing-doc', 'X', rep, label='stg', run={'T2': {'result': 'FAIL', 'evidence': 'x'}})
        hb2 = open(ur2, encoding='utf-8').read()
        expect('a retest run adds a second "<env> run" section; the first stays; its FAIL decides the row, the earlier PASS named',
               ur2 == u1 and hb2.count('## stg run ') == 2 and '| T2 | 1. Menu > List > All tab. | Newest first. | FAIL (stg T2) · stg: pass (T2) | **stg** ![T2: list](https://img/s2.png)<br>**stg** x |' in hb2)
        before = _pub_read('T9:testing-doc')
        expect('relayout: the same doc and text again, no new round or run; an unpublished key is refused',
               relayout('T9:testing-doc') == u1 and open(u1, encoding='utf-8').read() == hb2 and len(_pub_read('T9:testing-doc')['rounds']) == len(before['rounds'])
               and len(_pub_read('T9:testing-doc')['runs']) == len(before['runs']))
        refused('relayout: an unpublished key -> refused', lambda: relayout('T0:testing-doc'), 'no published record')
        refused('relayout: a link no record holds -> refused', lambda: relayout('https://docs.google.com/document/d/NOPE/edit'), 'no published record holds this link')
        u3 = publish('T9:testing-doc', 'X', w(os.path.join(tmp, 'h3.md'), doc.replace('| T1 |', '| T3 |')), label='fix round')
        hb3 = open(u3, encoding='utf-8').read()
        expect('a fix round after a run: a fresh version on top, both runs, the tested round 2 whole; the untested round 1 stays a date',
               u3 == u1 and '| T3 | 1. Menu > List > All tab. | Newest first. | | |' in hb3 and hb3.count('## stg run ') == 2 and hb3.index('| T3 |') < hb3.index('## stg run ')
               < hb3.index('## Round 2') and '## Round 1' not in hb3 and hb3.count('Replaced drafts (not tested)') == 1)
        vr = {'V1': {'result': 'PASS', 'evidence': '![V1: list](https://img/v1.png)', 'screen': 'T3 list'}, 'V2': {'result': 'PASS', 'evidence': '`GET /l -> 200` [l](https://f/l)', 'case': 'T3'},
              'A1': {'result': 'OUT OF SCOPE', 'evidence': '', 'screen': 'App only'}}
        with contextlib.redirect_stderr(io.StringIO()):
            publish('T9:testing-doc', 'X', rep, label='stg', run=vr, run_id='R1-Q1')
            u4 = publish('T9:testing-doc', 'X', rep, label='stg', run=dict(vr, V2=dict(vr['V2'], result='FAIL')), run_id='R1-Q1')
        hb4 = open(u4, encoding='utf-8').read()
        expect('markdown: checks V1 (screen "T3 ...") + V2 (case T3) fill row T3 (FAIL > PASS, ids, evidence); same --run-id replaces',
               u4 == u1 and '| T3 | 1. Menu > List > All tab. | Newest first. | FAIL (V1, V2) | **V1** PASS: ![V1: list](https://img/v1.png)<br>**V2** FAIL: `GET /l -> 200` [l](https://f/l) |' in hb4
               and hb4.count('## stg run ') == 3)
        with contextlib.redirect_stderr(io.StringIO()):
            hb5 = open(publish('T9:testing-doc', 'X', rep, label='local', run={'L1': {'result': 'PASS', 'evidence': 'x', 'screen': 'App only'}}, run_id='R2-Q1'), encoding='utf-8').read()
        expect('a later run on other rows: each row from the newest run covering it; both sections kept',
               '| FAIL (V1, V2) |' in hb5 and hb5.count('## stg run ') == 3 and hb5.count('## local run ') == 1)
        with contextlib.redirect_stderr(io.StringIO()):
            publish('T9:testing-doc', 'X', rep, label='stg', run=vr, run_id='R1-Q1')
            hb6 = open(publish('T9:testing-doc', 'X', rep, label='local', run={'T3': {'result': 'NOT TESTED', 'evidence': '', 'why': 'PO field read-only'}}, run_id='R3-Q1'), encoding='utf-8').read()
        expect('a later NOT TESTED never replaces an earlier PASS: both envs named, the why kept, each evidence by env; all sections kept',
               '| PASS (stg V1, V2) · local: not tested (T3) — PO field read-only | **stg** **V1** PASS' in hb6 and '<br>**local** PO field read-only |' in hb6
               and hb6.count('## stg run ') == 3 and hb6.count('## local run ') == 2)
        rt = '| # | Steps | Result | Evidence |\n|---|---|---|---|\n| T1 | a | | |\n'
        rc = lambda *rs: _runs_cells(rt, [{'label': e, 'cells': c} for e, c in rs])['T1']['result']
        expect('_runs_cells: later FAIL beats PASS (env named), later PASS after FAIL decides, two envs join; one run as is',
               rc(('stg', {'T1': {'result': 'PASS'}}), ('local', {'A1': {'result': 'FAIL', 'case': 'T1'}})) == 'FAIL (local A1) · stg: pass (T1)'
               and rc(('stg', {'T1': {'result': 'FAIL'}}), ('stg', {'T1': {'result': 'PASS'}}), ('local', {'T1': {'result': 'PENDING'}})) == 'PASS (stg T1) · stg: fail (T1) · local: pending (T1)'
               and rc(('stg', {'V1': {'result': 'PASS', 'case': 'T1'}, 'V2': {'result': 'PASS', 'case': 'T1'}}), ('local', {'A1': {'result': 'PASS', 'case': 'T1'}})) == 'PASS (stg V1, V2 + local A1)'
               and rc(('stg', {'T1': {'result': 'PASS'}})) == 'PASS'
               and rc(('stg', {'T1': {'result': 'NOT TESTED', 'why': 'x'}}), ('local', {'T1': {'result': 'NOT TESTED', 'why': 'y'}})) == 'NOT TESTED · stg: not tested (T1) — x · local: not tested (T1) — y')
        expect('_table_rows: a multi-line cell (a why with a newline) stays one row', _table_rows(rt, {'T1': {'result': 'NOT TESTED', 'evidence': 'a\nb'}})[1].endswith('| T1 | a | NOT TESTED | a b |\n'))
        expect('run_gaps: a row an earlier published run covers is no gap (a run of the app part needs no NOT TESTED filler)',
               run_gaps(rt, {'A1': {'result': 'PASS', 'screen': 'App only'}}) == ['T1'] and not run_gaps(rt, {'A1': {'result': 'PASS', 'screen': 'App only'}}, [{'label': 'stg', 'cells': {'T1': {'result': 'PASS'}}}]))
        expect('_row_cells: a row\'s own check next to a FAIL variant reads FAIL (ids in natural order); an unknown result never reads PASS',
               _row_cells(rt, {'V10': {'result': 'PASS', 'case': 'T1'}, 'V2': {'result': 'FAIL', 'case': 'T1'}, 'T1': {'result': 'PASS'}})['T1']['result'] == 'FAIL (T1, V2, V10)'
               and _row_cells(rt, {'V1': {'result': '', 'case': 'T1'}, 'V2': {'result': 'PASS', 'case': 'T1'}})['T1']['result'] == 'NOT TESTED (V1, V2)')
        expect('run_gaps: a row no check covers (id, case or screen) is named; a covered one is not',
               run_gaps(open(os.path.join(tmp, 'h3.md'), encoding='utf-8').read(), {'A1': {'result': 'PASS', 'screen': 'App only'}}) == ['T3'] and not run_gaps(open(os.path.join(tmp, 'h3.md'), encoding='utf-8').read(), vr))
        nr = publish('T7:testing-doc', 'X', rep, run={})
        expect('a run without a human doc: the report is published by <task>:qa-report', _pub_read('T7:qa-report').get('url') == nr)
        legacy = ''.join(f'Testing doc: [https://d/{i}](https://d/{i})\n\n' for i in range(7)) + 'Testing goals (AI): x\nThe ask.\n'
        expect('links block: 7 legacy lines -> one human + one AI line, the rest kept',
               links_block(legacy, 'https://h', 'https://a') == '**Testing doc (human):** [open](https://h)\n\n**Testing doc (AI):** [open](https://a)\n\nThe ask.\n'
               and links_block(links_block(legacy, 'https://h', 'https://a'), 'https://h', 'https://a').count('Testing doc') == 2)
        calls, st = [], {'s': 'in progress', 'd': 'Testing doc: https://old\n\nThe ask.'}
        g['_tracker'] = lambda *a: calls.append(a) or (a[0] == 'describe' and st.update(d=a[2])) or ''
        g['task'] = lambda t: {'id': t, 'name': 'n', 'status': st['s'], 'description': st['d']}
        refused('finish: no AI doc -> refused, nothing written', lambda: finish('T8', human), 'no AI testing doc')
        refused('finish: a human check no AI row ran -> refused', lambda: finish('T9', w(os.path.join(tmp, 'h4.md'), hm2), ai=a2p), 'T2 have no AI row')
        refused('finish: the refusal names the AI row and the doc command per check', lambda: finish('T9', w(os.path.join(tmp, 'h4.md'), hm2), ai=a2p),
                'devtools.py cases add T9 with case(s) {"id": "A<n>", "type": "positive", "check": "T2", ...}, cases result once run, then devtools.py doc "<title>" cases --key T9:testing-ai')
        a5 = w(os.path.join(tmp, 'a5.md'), a2.replace('| A3 | edge | GET /list, no rows | 200, [] | | |', '| A3 | edge | GET /list, no rows | 200, [] | NOT_TESTED_LOCAL | |'))
        with contextlib.redirect_stderr(io.StringIO()):
            publish('T5:testing-ai', 'X', a5)
        refused('finish: the newest published AI round (the caller\'s) is judged: its NOT_TESTED_LOCAL row no human check carries -> refused',
                lambda: finish('T5', human, ai=a5), 'A3 are NOT_TESTED_LOCAL')
        expect('finish refused before any tracker write', not calls)
        finish('T9', human, ai=a2p)
        expect('finish with the last loop round\'s AI doc adds no second round', open(ua, encoding='utf-8').read().count('## Round ') == 1)
        cf0, g['CFG'] = g['CFG'], {**CFG, 'docs': {'testingDocs': 'human'}}   # AI doc off: the doc given counts, not the stale published round (no T2 row)
        fs = lambda src: g['_finish_strict']({'task': 'T9', 'guide': w(os.path.join(tmp, 'h4.md'), hm2), 'ai': None, 'ai_src': src, 't': {}, 'ts': {}})
        expect('finish with the AI doc off: judges the AI doc given (its rows ran T2), never the stale published round', fs(w(os.path.join(tmp, 'a6.md'), a2.replace('| A1 (T1) |', '| A1 (T1 T2) |')))[0] and fs(None)[0]); g['CFG'] = cf0
        refused('finish: a URL other than the doc the key has -> refused (pass the file)', lambda: finish('T9', human, ai='https://other/doc'), 'already is')
        d = next(a[2] for a in calls if a[0] == 'describe')
        expect('finish: links block (human + AI) on top, no comment, status review',
               d.startswith(f'**Testing doc (human):** {u1}\n\n**Testing doc (AI):** {ua}\n') and 'https://old' not in d
               and not [a for a in calls if a[0] == 'comment'] and calls[-1] == ('status', 'T9', 'review'))
        calls.clear(); st['s'] = 'promoted'
        finish('T9', human, ai=a2p)
        expect('finish on a promoted task: docs, status never moved back', not [a for a in calls if a[0] == 'status'])
        g0, st['s'] = g['_tracker'], 'in progress'
        def _skip(*a):   # a parent with open subtasks: crafty.py tracker status exits 1 with SKIPPED
            if a[0] == 'status':
                raise SystemExit('failed (exit 1): tracker status T9\ntracker: SKIPPED: T9 not set to review: it follows its 2 open subtask(s)')
            return g0(*a)
        g['_tracker'] = _skip
        with contextlib.redirect_stderr(io.StringIO()) as fe:
            finish('T9', human, ai=a2p)
        g['_tracker'] = g0
        expect('finish on a parent with open subtasks: status kept (it follows them), no failure', 'status kept: T9 not set to review' in fe.getvalue())
        expect('finish twice: the description holds both links once, on top',
               st['d'].startswith(f'**Testing doc (human):** {u1}\n\n**Testing doc (AI):** {ua}\n') and st['d'].count(u1) == 1 and st['d'].count(ua) == 1)
        sv = {x: g[x] for x in ('read_tracking', 'task', 'refresh_mr_docs')}; calls.clear()
        g.update(read_tracking=lambda: {'tasks': {'T9': {'mrs': ['web!5', 'web!6']}, 'B1': {'mrs': ['web!5']}, 'B2': {'mrs': ['web!7']}, 'N1': {'mrs': ['web!6']}}},
                 task=lambda t: {'id': t, 'name': 'n' if t in ('T9', 'N1') else '[Bug] b', 'status': 'promoted', 'description': st['d'] if t == 'T9' else 'Saw x.'},
                 refresh_mr_docs=lambda t, host=None, states=None: [])
        task_index('T9', lambda x: x.update(cases={'tasks': 'T9, bug B3'}))
        try:
            finish('T9', human, ai=a2p)
        finally:
            g.update(sv); task_index('T9', lambda x: x.pop('cases', None))
        bd = {a[1]: a[2] for a in calls if a[0] == 'describe'}
        expect(f'finish: a [Bug] task with only its MRs or named in its cases tasks row gets the same doc links; other MRs or no bug prefix: none ({sorted(bd)})',
               sorted(bd) == ['B1', 'B3'] and all(v.startswith(f'**Testing doc (human):** {u1}\n\n**Testing doc (AI):** {ua}\n') and v.endswith('Saw x.') for v in bd.values()))
        sv = {x: g[x] for x in ('_tracker', 'read_tracking', 'refresh_mr_docs', 'task')}; views = []   # retro 2026-11-22: UP-T1..T5 read as tasks, 401 each
        g.update(_tracker=lambda *a: (views.append(a[1]) or (f'failed to fetch task {a[1]}: 401 Unauthorized' if a[1] != 'T9' else json.dumps({'id': 'T9', 'name': 'n', 'status': 'promoted', 'description': st['d']}))) if a[0] == 'view' else calls.append(a) or '',
                 read_tracking=lambda: {'tasks': {}}, refresh_mr_docs=lambda t, host=None, states=None: [], task=saved['task'])
        task_index('T9', lambda x: x.update(cases={'tasks': 'UP-T1'}))
        try:
            with contextlib.redirect_stderr(io.StringIO()) as fe:
                finish('T9', human, ai=a2p)
            calls.clear()
            refused('finish: an unreadable task (401 twice) -> one line naming the auth check, nothing written', lambda: finish('T8', human, ai=a2p), 'check tracker auth (crafty.py tracker view T8')
        finally:
            g.update(sv); task_index('T9', lambda x: x.pop('cases', None))
        expect(f'finish: a cases "tasks" word that is no task (401) -> one retry, one skip line, finish goes on ({views})',
               views.count('UP-T1') == 2 and views.count('T8') == 2 and 'UP-T1 is no task id' in fe.getvalue() and not calls)
        jb = {'err': 'Team not authorized', 'ECODE': 'OAUTH_027'}
        expect('a JSON error body (no id) is a failed read with its reason, retried as an auth error',
               view_failed('X1', jb) == 'tracker view X1 failed (Team not authorized)' and AUTH_FAIL.search(view_why(jb)) and not view_failed('X1', {'id': 'X1'}))
        expect('_merge_val (K32): nested dicts per key, type clash keeps the first, a prefix still appends, a repeat adds nothing',
               _merge_val({'a': {'x': 1}}, {'a': {'y': 2}}, 'B') == {'a': {'x': 1, 'y': 2}} and _merge_val(['a'], 'b', 'B') == ['a'] and _merge_val('a', ['b'], 'B') == 'a'
               and _merge_val('A; B: xy', 'x', 'B') == 'A; B: xy; B: x' and _merge_val('A; B: x', 'x', 'B') == 'A; B: x')
        rm0 = g['refresh_mr_docs']; calls.clear(); st['s'] = 'in progress'
        g['refresh_mr_docs'] = lambda t, host=None, states=None: states.extend([('web!5', 'opened', False), ('web!6', 'merged', True)]) or []
        with contextlib.redirect_stderr(io.StringIO()) as fe:
            refused('finish: an open MR without its tester guide line -> refused', lambda: finish('T9', human, ai=a2p), 'web!5 have no tester guide')
        g['refresh_mr_docs'] = rm0
        expect('finish lists each MR with its tester guide state; refused before the status move',
               'MR web!5 (opened): tester guide MISSING' in fe.getvalue() and 'MR web!6 (merged): tester guide linked' in fe.getvalue() and not [a for a in calls if a[0] == 'status'])
        hc = []
        cf0, pn0 = g['changed_files'], g['push_new']; g['push_new'] = lambda w, s: hc.append('push')
        seen_b, was = [], {'title': 't', 'description': '## Summary\nold words\n\n## Follow-ups\n- nit: `a.ts:3`: rename x\n  more of x\n* star\nplain words\n\n## Notes\n- see https://x/n\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n' + FOOTER + '\n'}
        g.update(remote=lambda w: ('gitlab', 'g/r'), changed_files=lambda w, b: [], _run=lambda *a, **k: 'f/x', _host=lambda v, **a: hc.append(v) or seen_b.append(a.get('body')) or (
            [{'iid': 5, 'web_url': 'https://h/g/r/5'}] if v == 'mr.list' else was if v == 'mr.get' else {'web_url': 'https://h/g/r/5'}))
        u = mr_create('.', 'fix(x): y (T9)', '## Summary\n## Changes\n## How tested\n| Host | State |\n|---|---|\n| Not run | nothing |\n## Risks\n## Links\n', 'main')
        expect('mr: an open MR from the branch gets its new commits, then is edited (mr.update), never a second one', u == 'https://h/g/r/5' and hc == ['mr.list', 'push', 'mr.get', 'mr.update'])
        nb = seen_b[-1]
        expect('mr again: the open MR keeps its follow-ups and notes, above the footer, once; the rest is the new render',
               nb.count('- nit: `a.ts:3`: rename x\n  more of x\n* star\nplain words\n') == 1 and nb.count('- see https://x/n\n\n| a | b |\n|---|---|\n| 1 | 2 |\n') == 1 and 'old words' not in nb and (not FOOTER or nb.index('## Notes') < nb.index(FOOTER)) and keep_sections(nb, {'description': nb}) == nb)
        ta, tb = '| a |\n|---|\n| 1 |\n', '| b |\n|---|\n| 2 |\n'
        two = keep_sections('## Notes\n' + ta, {'description': f'## Notes\n{ta}\n{tb}'})
        expect('mr again: another table in the notes keeps its rows and stays its own table', f'{ta}\n{tb}' in two and two.count('|---|') == 2 and keep_sections(two, {'description': two}) == two)
        was.pop('title'); hc.clear()
        refused('mr again: an open MR whose body cannot be read is not rewritten', lambda: mr_create('.', 'fix(x): y (T9)', '## Summary\n## Changes\n## How tested\n| Not run | nothing |\n## Risks\n## Links\n', 'main'), 'its body was not read')
        expect('... and gets no mr.update', 'mr.update' not in hc); g['push_new'] = pn0
        made, rt1, h1 = [], g['read_tracking'], g['_host']
        g['read_tracking'] = lambda *a: {'tasks': {'T9': {'mrs': ['web!8', 'app!9']}}}
        g['_host'] = lambda v, **a: [] if v == 'mr.list' else made.append(a.get('body', '')) or {'web_url': 'https://h/g/r/6'}
        tob, g['task_of_branch'] = g['task_of_branch'], lambda b: 'T9'
        pg0, g['prior_gate'] = g['prior_gate'], lambda *a: None
        mr_create('.', 'fix(x): y (T9)', '## Summary\n## Changes\n## How tested\n| Not run | nothing |\n## Risks\n## Links\n- **Sibling MRs:** web!8 (merge order: producers first)\n', 'main')
        g['read_tracking'], g['_host'], g['task_of_branch'], g['prior_gate'] = rt1, h1, tob, pg0
        expect('mr: the Sibling MRs line gains the task\'s other tracked MRs', 'app!9' in made[0] and made[0].count('web!8') == 1)
        hc.clear(); uc = mr_create('.', 'fix(x): y (T9)', '## Summary\n## Changes\n## How tested\n| Not run | nothing |\n## Risks\n## Links\n', 'main', check=True)
        with contextlib.redirect_stderr(io.StringIO()):
            g['PROSE_OK'] = ''; (refused if os.path.exists(os.path.join(KIT_DIR, 'skills/crafty/references/templates.md')) else lambda *x: None)('mr --check: an over-limit body is refused before the push (a test kit without templates.md has no limits)', lambda: mr_create('.', 'fix(x): y', '## Summary\n' + 'word ' * 400 + '\n## Changes\n## How tested\n## Risks\n## Links\n', 'main', check=True), 'mr-body refused'); g['PROSE_OK'] = 'selftest'
        expect('mr --check: the gates only, no git host call (CHECK OK)', uc.startswith('CHECK OK') and hc == [])
        tg0, g['title_gap'] = g.get('title_gap'), lambda w, t: 'TITLE no tag'
        refused('mr --check: a title precheck would refuse stops before the push', lambda: mr_create('.', 'fix(x): y (T9)', '## Summary\n', 'main', check=True), 'TITLE no tag')
        g['title_gap'] = tg0 or (lambda w, t: '')
        rt2, g['read_tracking'] = g['read_tracking'], lambda *a: {'tasks': {'T9': {'mrs': ['web!8', 'app!9']}, 'T8': {'mrs': ['web!1', 'web!2']},
                                                                            'T7': {'mrs': ['web!1', 'app!2'], 'mergeAfter': ['web!1>app!2']}}}
        with contextlib.redirect_stderr(oh := io.StringIO()):
            for t in ('T9', 'T8', 'T7'):
                order_hint(t)
        g['read_tracking'] = rt2
        expect('finish hints the merge order only for MRs in several repos with none registered', oh.getvalue().count('no merge order') == 1 and 'app, web' in oh.getvalue())
        mb = {'b': '## Summary\nx\n\n' + FOOTER + '\n'}
        g['_host'] = lambda v, **a: {'title': 't', 'description': mb['b']} if v == 'mr.get' else (mb.update(b=a['body']) or {'web_url': 'https://h/g/r/5'})
        fx = lambda p, s='nit': {'mr': 'https://h/g/r/5', 'file': 'a.ts', 'line': 3, 'severity': s, 'problem': p}
        n1 = followups([fx('rename x'), fx('rename  x', 'should-fix'), fx('add a test')], 'https://h/g/r/-/merge_requests/5')
        n2 = followups([fx('add a test'), fx('trim y')], 'https://h/g/r/-/merge_requests/5')
        mb['b'] = mb['b'].replace('\n', '\r\n'); n3 = followups([fx('trim y'), fx('z')], 'https://h/g/r/merge_requests/5')   # GitLab's form without /-/ too
        u5, u55 = 'https://h/g/r/-/merge_requests/5', 'https://h/g/r/-/merge_requests/55'
        expect('followups: a review report ({"findings": [...]}), a bare list and a string finding all read as finding objects; other shapes drop',
               [len(findings_list(x)) for x in ({'findings': [{'mr': u5}, 'rename x', 3]}, [{'mr': u5}], {'mr': u5, 'problem': 'p'}, 'x', None)] == [2, 1, 1, 0, 0] and len(of_mr(findings_list({'findings': ['rename x']}), u5, [u5])) == 1)
        expect('followups: per MR, a finding naming /55 is not /5; one naming no MR goes to each', [len(of_mr([{'mr': u55}, {'mr': '-'}], u, [u5, u55])) for u in (u5, u55)] == [1, 2])
        expect('followups: the short form (<repo>!<n>, with or without its group) names its MR only', [[len(of_mr([{'mr': x}], u, [u5, u55])) for u in (u5, u55)] for x in ('r!55', 'g/r!5', 'MR r!5', 'q!5')] == [[0, 1], [1, 0], [1, 0], [1, 1]])
        expect('followups: "## Follow-ups" above the footer, a bullet per finding, a repeat (file + problem) once, CRLF too',
               len(n1) == 2 and len(n2) == 1 and n3 == ['nit: `a.ts:3`: z'] and mb['b'].count('## Follow-ups') == 1 and mb['b'].count('- ') == 4 and mb['b'].index('trim y') < mb['b'].index(FOOTER))
        expect('followups: revy keys where / evidence / change; no text, no bullet', followups([{'where': 'b:9', 'evidence': 'e  f', 'change': 'c'}, {'where': 'c:1'}], u5) == ['should-fix: `b:9`: e f -> c'])
        g.update(remote=saved['remote'], changed_files=cf0, _run=saved['_run'], _host=saved['_host'])
        seen = []
        ADAPTERS['report']['markdown']['evidence'] = lambda a: seen.append(a['folder']) or {'folderId': a['folder'] or 'F1', 'folderLink': 'https://f/F1', 'files': {}}
        make_evidence('e', [], key='T9:evidence'); ev = make_evidence('e', [], key='T9:evidence')
        expect('evidence by key: the second run reuses the task folder', seen == [None, 'F1'] and ev['folderLink'] == 'https://f/F1')
        ev0 = ADAPTERS['report']['markdown']['evidence']
        ADAPTERS['report']['markdown']['evidence'] = lambda a: {'folderId': a['folder'], 'folderLink': 'https://f/F2', 'files': {os.path.basename(f): {'id': '1'} for f in a['files']}}
        _pub_update('T9:evidence', files={'gone.png': {'sha': '0', 'file': {'id': '0'}}})
        make_evidence('e', [w(os.path.join(tmp, 'shot.txt'), 's')], key='T9:evidence', folder='F2')
        ADAPTERS['report']['markdown']['evidence'] = ev0
        expect('evidence by key: another folder starts its own file list', list(_pub_read('T9:evidence')['files']) == ['shot.txt'])
        rk = {k: g[k] for k in ('REPORT_TYPE', 'RCFG', '_evidence_command')}
        try:   # report command: evidence = reports.evidenceCommand, else the run folder (said)
            g.update(REPORT_TYPE='command', RCFG={})
            with contextlib.redirect_stderr(io.StringIO()) as se:
                _command_evidence.said = False; e0 = make_evidence('e', []); make_evidence('e', [])
            g.update(RCFG={'evidenceCommand': 'up {files}'}, _evidence_command=lambda a: {'folderLink': 'https://f/E1', 'label': a['name'], 'files': {}})
            e1 = make_evidence('e', [])
        finally:
            g.update(rk)
        expect('report command: evidence goes to reports.evidenceCommand (native); unset: stays in the run folder, said once',
               e0 == {} and se.getvalue().count('no reports.evidenceCommand') == 1 and e1.get('folderLink') == 'https://f/E1')
        w(os.path.join(kp('agents'), 'd1', 'resume.json'), json.dumps({'steps': [{'step': 'loop', 'item': 'T6 T4', 'evidence': 'round 1 PASS', 'at': '2026-10-29T10:00:00'}]}))
        refused('finish: an AI doc link the kit never published (its gates never ran) -> refused', lambda: finish('T6', human, ai='https://x/ai-doc'), 'testing-ai https://x/ai-doc was never published')
        r0 = {'at': '2026-10-29 10:00', 'seq': 1.0, 'label': '', 'ext': '.md', 'body': ''}
        for k in ('T6', 'CU-T6'):
            _pub_write(f'{k}:testing-ai', {'key': f'{k}:testing-ai', 'title': 'a', 'url': 'https://x/ai-doc', 'rounds': [r0], 'runs': []})
        refused('finish: a human doc the gates refuse -> refused before the AI doc publishes (nothing written)', lambda: finish('T6', w(os.path.join(tmp, 'hbad.md'),
                doc.replace('| Logins | planner role |', '| Logins |  |')), ai='https://x/ai-doc'), 'header cell(s) Logins')
        expect('finish: the refused human doc left the AI doc unpublished', len(_pub_read('T6:testing-ai')['rounds']) == 1)
        calls.clear(); finish('T6', human, ai='https://x/ai-doc')
        expect('finish: an unreadable AI doc (a URL) skips the case checks', any(a[0] == 'status' for a in calls))
        dsg = g['doc_section_gaps']; g.update(doc_section_gaps=lambda k, b: ['Checks missing'] if k == 'testing-doc' else [], PROSE_OK='')
        try:
            refused('finish: a human doc a publish gate (sections) refuses -> refused', lambda: finish('T4', human, ai=a2p), 'Checks missing')
        finally:
            g.update(doc_section_gaps=dsg, PROSE_OK='selftest')
        expect('finish: every publish gate of both docs runs before any write (the AI doc stays unpublished)', not _pub_read('T4:testing-ai'))
        task_index('T6', lambda x: x.update(spec={'title': 't'})); _pub_update('T6:testing-doc', url='https://x/h'); calls.clear()
        w(os.path.join(kp('agents'), 'd1', 'resume.json'), json.dumps({'steps': [{'step': 'loop', 'item': 'CU-T6 B7', 'evidence': 'round 1 PASS', 'at': '2026-10-29T10:00:00'}]}))
        g['TAG'], tg = 'CU-', g['TAG']
        try:
            refused('finish: a human doc link the kit never published (its gates never ran) -> refused', lambda: finish('CU-T6', 'https://x/hand', ai='https://x/ai-doc'), 'never published by the kit')
            _pub_write('CU-T6:testing-doc', {'key': 'CU-T6:testing-doc', 'title': 'h', 'url': 'https://x/h', 'rounds': [{'at': '2026-10-29 10:00', 'seq': 1.0, 'label': '', 'ext': '.md', 'body': doc}], 'runs': []})
            calls.clear(); finish('CU-T6', 'https://x/h', ai='https://x/ai-doc')
        finally:
            g['TAG'] = tg
        sw = [a[0] for a in calls if a[0] in ('update', 'describe')]
        st0, CFG['steps'] = CFG.get('steps'), {'docs': {'testing-doc': 'off', 'testing-ai': 'off'}, 'policy': {'precheck': {'LOOP': 'off'}}}
        tg0, g['spec_trace_gaps'], s_id = spec_trace_gaps, lambda t: ['S9'], ''
        try:
            try:
                finish('T6', '-')
            except SystemExit as e:
                s_id = str(e)
            CFG['steps']['docs']['goals'] = 'off'
            with contextlib.redirect_stderr(io.StringIO()) as se6:
                calls.clear(); finish('T6', '-')
        finally:
            CFG['steps'], g['spec_trace_gaps'] = st0, tg0
        expect('finish: an S-id no case cites is refused with the docs off, passes with steps.docs.goals off too (no cases spec is due)', 'S9 have no test case' in s_id)
        expect('finish on a spec-rendered task (tagged id too): links into its spec (tracker update), never describe; steps.docs off: no write',
               sw == ['update'] and not [a for a in calls if a[0] in ('update', 'describe')] and 'no doc link to add' in se6.getvalue())
        calls.clear(); finish('B7', 'https://x/h', ai='https://x/ai-doc')
        expect('finish: a [Bug] task links docs the kit published under its fixing task\'s key; the links stay keyed there',
               any(a[0] == 'describe' and a[1] == 'B7' and 'https://x/h' in a[2] for a in calls) and not _pub_read('B7:testing-doc'))
        calls.clear(); g['PROSE_OK'], po = 'brief item list', g['PROSE_OK']; g['TAG'], tg = 'CU-', g['TAG']
        try:
            finish('CU-T6', 'https://x/h', ai='https://x/ai-doc')
        finally:
            g['PROSE_OK'], g['TAG'] = po, tg
        expect('finish --prose-ok passes through to the spec update (proseOk)', [json.loads(a[3]).get('proseOk') for a in calls if a[0] == 'update'] == ['brief item list'])
    finally:
        ADAPTERS['report']['markdown']['evidence'] = kept_evidence
        g.update(saved); shutil.rmtree(tmp, ignore_errors=True)


def _report_selftest(expect):
    """Shared checks, then each report adapter's selftest(expect, tmp, md) (no network)."""
    import contextlib as _c, io
    g, tmp = globals(), tempfile.mkdtemp()   # arch-ok: runs in devtools.py, whose kitbag import puts tempfile under <runtime>/tmp
    saved = {k: g[k] for k in ('REPORT_TYPE', 'kit_path', 'RCFG')}
    md, png = os.path.join(tmp, 'r.md'), os.path.join(tmp, 's.png')
    with open(md, 'w', encoding='utf-8') as fh:
        fh.write('# T\n\n---\n' + ''.join(f'- b{i}\n' for i in range(151)) + '```\nx\n```\n')
    open(png, 'wb').close()

    def use(report_type, rcfg):
        g.update(REPORT_TYPE=report_type, RCFG=rcfg)
    try:
        g['kit_path'] = lambda n, create=False: tmp
        use('gdocs', {'evidence': 'command', 'evidenceCommand': _q(sys.executable) + ' -c "import sys,os; print(\'folder https://b.ex/\' + sys.argv[1]); [print(os.path.basename(f), \'https://b.ex/\' + os.path.basename(f)) for f in sys.argv[2:]]" {name} {files}'})
        ev = make_evidence('run1', [png])
        use('gdocs', {'evidence': 'local'})
        expect('evidence store: command -> a link per file + the folder; local keeps the files (any report type)', ev.get('folderLink') == 'https://b.ex/run1' and ev['files']['s.png']['src'] == 'https://b.ex/s.png' and make_evidence('e', [png]) == {})
        use('no-such-type', {}); err = io.StringIO()
        try:
            with _c.redirect_stderr(err):
                make_doc('T', md)
        except SystemExit as e:
            expect('a report type with no adapter: exit 3 + one line naming it', e.code == 3 and 'reports.type no-such-type: no such report adapter' in err.getvalue())
        else:
            expect('a report type with no adapter: exit 3 + one line naming it (make_doc returned)', False)
        tl = with_tags('# T\n\nx\n', '.md', ['wave-2'])   # owner 2026-11-24
        expect('doc tags: a Tags line under the title (once, replaced), first in an HTML body; every adapter native',
               tl == '# T\n\nTags: wave-2\n\nx\n' and with_tags(tl, '.md', ['bug']) == '# T\n\nTags: bug\n\nx\n' and with_tags(tl, '.md', []) == '# T\n\nx\n'
               and with_tags('<body><p>x</p>', '.html', ['bug']) == '<body><p>Tags: bug</p><p>x</p>' and all(x.get('tags') for x in ADAPTERS['report'].values()))
        for name, adapter in ADAPTERS['report'].items():
            if adapter.get('selftest'):
                use(name, {}); adapter['selftest'](expect, tmp, md)
    finally:
        g.update(saved); shutil.rmtree(tmp, ignore_errors=True)
