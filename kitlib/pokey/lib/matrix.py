"""matrix.py: one UI case at every variant it needs, in one browser (port of lib/matrix.py; ui_checks.matrix: a context each).
Usage: python -X utf8 <kit>/kitlib/pokey/lib/matrix.py --case A3 --script case.py --out <dir> [--task <id>] [--agent <id>] [--target <t>]
  [--tenant <x>] [--as <user>] [--path </screen>] [--parallel <n>]
  case.py: def main(v): return {'result': 'PASS'}   v: page, tag, viewport, locale, theme, fontScale, b (browser.py), ui (ui_checks.py), out, case
  (hit_test, layout_issues, contrast, open_nav: a narrow screen's collapsed nav opened first)
Exit codes: 0 all variants PASS · 1 a FAIL · 2 usage."""
import importlib.util, json, os, os.path as osp, re, sys, time

SKILLS = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
sys.path[0] = SKILLS   # skills/: _kit + pokey.lib, never this folder


def arg(argv, k):
    return argv[argv.index('--' + k) + 1] if '--' + k in argv and argv.index('--' + k) + 1 < len(argv) else ''


def main(argv):
    """Run UI matrix tests across configured qa.matrix or recorded task matrixScope variants."""
    if not (arg(argv, 'case') and arg(argv, 'script') and arg(argv, 'out')):
        print('\n'.join(__doc__.split('\n')[:6]), file=sys.stderr)
        return 0 if '--help' in argv or '-?' in argv else 2
    if arg(argv, 'agent'):
        os.environ['CLAUDE_AGENT'] = arg(argv, 'agent')
    from _kit import params
    from pokey.lib import browser as b, ui_checks as ui
    cfg, case, task = ui.qa_cfg(), arg(argv, 'case'), arg(argv, 'task')
    # the variants: the task's recorded scope (devtools.py matrix-scope <task> --dir <wt>), else the full qa.matrix
    if task:
        try:
            with open(osp.join(b.kit_path('tasks'), re.sub(r'[^\w.-]', '_', task) + '.json'), encoding='utf-8-sig') as h:
                sc = (json.load(h).get('cases') or {}).get('matrixScope')
        except (OSError, ValueError):
            sc = None
    else:
        sc = {'scope': 'full', 'matrix': cfg.get('matrix') or {}}
    if not (sc or {}).get('matrix'):
        print(f'matrix: task {task} has no recorded scope: python -X utf8 <kit>/kitlib/crafty/devtools.py matrix-scope {task} --dir <worktree>, then again', file=sys.stderr)
        return 2
    out = osp.abspath(arg(argv, 'out'))
    spec = importlib.util.spec_from_file_location('kit_matrix_case', osp.abspath(arg(argv, 'script')))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    t0 = time.time()
    os.makedirs(out, exist_ok=True)
    s = b.session(target=arg(argv, 'target') or None, tenant=arg(argv, 'tenant') or None, as_=arg(argv, 'as') or None)
    run = cfg.get('matrixRun') or {}
    try:
        if arg(argv, 'path'):
            b.go(s.page, arg(argv, 'path'))
        rows = ui.matrix(s, lambda v: mod.main({**v, 'b': b, 'ui': ui, 'out': out, 'case': case}), sc['matrix'],
                         parallel=int(arg(argv, 'parallel') or 0) or int(run.get('parallel') or 4), variant_sec=int(params.num('qa.matrixRun.variantSec') or params.spec('qa.matrixRun.variantSec')['default']))   # 0: the default
    finally:
        s.done()
    line, fails = ui.matrix_line(rows, sc), [x for x in rows if not ui.passed(x['result'])]
    with open(osp.join(out, f'{case}-matrix.json'), 'w', encoding='utf-8') as h:
        json.dump({'case': case, 'scope': sc.get('scope'), 'reason': sc.get('reason') or '', 'ms': int((time.time() - t0) * 1000), 'rows': rows, 'line': line}, h, indent=1, default=str)
    for x in rows:
        print(f"{'PASS' if ui.passed(x['result']) else 'FAIL'} {case} {x['variant']} {x.get('ms', '')} ms {json.dumps(x['result'], default=str)[:160]}")
    print(line)
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
