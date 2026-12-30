"""crafty check -Step typecheck for tsc: TS5103 (TypeScript newer than the tsconfig) -> one
retry with a temp tsconfig (ignoreDeprecations); errors in changed files, config errors and errors the merge base does not have (ts-errors.js) fail;
no list of the old errors, or over check.typecheckUnrunAbove of them = UNRUN.
Usage: import from crafty.lib.check (no CLI). Exit codes: none (library); typecheck returns an exit code or 'unrun'.
Sections: L16-105 typecheck · L108-167 known errors · L170-231 split errors · L234-261 gate sample
"""
import contextlib, datetime as dt, glob, json, os, os.path as osp, re, time
from collections import Counter

from _kit import paths
from _kit.jsonio import read_json, read_text, write_atomic
from crafty.lib import check_stamps as cs
from _kit import clock, params


# ---- typecheck: tsc through the gate into its own log
def project_of(cmd):
    """The one tsconfig a tsc command reads; None: ts-errors.js cannot repeat it (vue-tsc, a build, two projects)."""
    ps = re.findall(r'\s(?:-p|--project)[\s=]+"?([^"\s]+)"?', cmd)
    return None if len(ps) > 1 or re.search(r'vue-tsc|\s(-b|--build)\b', cmd) else (ps or ['tsconfig.json'])[0]


def _log_name(repo, lg):
    try:
        from crafty.lib.task_items import new_name
        return new_name('typecheck', repo, lg, cap=32)
    except (ImportError, AttributeError):
        return f'typecheck-{paths.slug(repo)}'


def typecheck(tc_cmd, ck):
    """Run tsc via gate into its log, returning exit code or 'unrun'."""
    from crafty.lib.gate import gate
    d = ck['dir']
    top = cs.git_top(d)
    top = osp.abspath(top) if top else None
    repo = osp.basename(top or d)
    lg = paths.kit_path('logs', create=True)
    log = osp.join(lg, _log_name(repo, lg) + '.log')
    tb = re.sub(r'-\d+$', '', osp.splitext(osp.basename(log))[0])   # 2 newest per repo kept; older after 1 h
    olds = sorted((f for f in glob.glob(osp.join(lg, '*.log')) if re.match(rf'^{re.escape(tb)}(-\d+)?\.log$', osp.basename(f), re.I)), key=osp.getmtime, reverse=True)[2:]
    for f in olds:
        if osp.getmtime(f) < time.time() - 3600:
            os.remove(f)
    one = project_of(tc_cmd)
    base = osp.abspath(osp.join(d, one or 'tsconfig.json'))
    tsc = 'tsc.cmd' if os.name == 'nt' else 'tsc'
    binp = next((p for x in paths.walk_up(d, top or d) if osp.exists(p := osp.join(x, 'node_modules', '.bin', tsc))), None)   # no git root: d alone
    ver, ts_ver = '5.0', ''
    if binp:
        ts_ver = str((read_json(osp.join(osp.dirname(osp.dirname(binp)), 'typescript', 'package.json')) or {}).get('version') or '')
        if ts_ver[:1].isdigit() and int(ts_ver.split('.')[0]) >= 6:
            ver = '6.0'
    raw = read_text(base) or ''
    mi = re.search(r'"ignoreDeprecations"\s*:\s*"([^"]*)"', raw)   # the marker skips a doomed first run (~1 GB)
    igd = mi.group(1) if mi else ''
    flag = osp.join(paths.kit_path('tsbuild', create=True), f'ts5103.{cs.hash12(f"{base.lower()}|{igd}|{ts_ver}")}.flag')
    out = []
    if osp.exists(flag):
        print(f'[check] TS5103 known (marker {osp.basename(flag)}): skipping the first tsc run')
    else:
        rc = gate(cmd=f'{tc_cmd} > "{log}" 2>&1', dir=d)
        out = (read_text(log) or '').splitlines()
        n_err = len([l for l in out if re.match(r'^(.+?\(\d+,\d+\): )?error TS\d+', l)])
        if not any('error TS5103' in l for l in out):
            if rc and n_err:
                return split_errors(out, rc, None, None, ck, log, one and (base, binp, None))
            for l in out:
                print(l)
            if rc and out:
                print(f'[check] typecheck log: {log}')
            return rc
        with open(flag, 'w', encoding='utf-8') as f:
            f.write(f"{base} | ignoreDeprecations '{igd}' | typescript {ts_ver}\n")
    cfg = {'extends': base.replace('\\', '/'), 'compilerOptions': {'ignoreDeprecations': ver}}
    if not re.search(r'"(files|include)"\s*:', raw):   # else tsc includes the temp config's folder
        pd = osp.dirname(base).replace('\\', '/')
        ex = ['node_modules', 'bower_components', 'jspm_packages']
        try:
            ex = list(json.loads(raw).get('exclude') or ex)
        except (ValueError, AttributeError):
            pass
        cfg['include'] = [f'{pd}/**/*']
        cfg['exclude'] = [e if osp.isabs(e) else f'{pd}/{e}' for e in ex]
    h = cs.hash12(d.lower())
    tmp = osp.join(paths.kit_path('cache', create=True), f'tsconfig.ts5103.{h}.{os.getpid()}.json')
    tsb = osp.join(paths.kit_path('tsbuild', create=True), f'{h}.ts5103.tsbuildinfo')
    tsc = f'"{binp}"' if binp else 'npx tsc'
    print(f"[check] typecheck TS5103 fallback: temp tsconfig (ignoreDeprecations {ver}), {binp or 'npx tsc'}")
    from crafty.lib.stack_presets import tsc_no_output
    fb = f'{tsc} -p "{tmp}" {tsc_no_output()} --pretty false --incremental --tsBuildInfoFile "{tsb}" >> "{log}" 2>&1'
    start = dt.datetime.now().astimezone()
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2)
        rc = gate(cmd=fb, dir=d)
    finally:
        if osp.exists(tmp):
            os.remove(tmp)
    out2 = (read_text(log) or '').splitlines()[len(out):]
    if rc == 3 and not out2:
        return 3
    if any('error TS5103' in l for l in out2) and osp.exists(flag):
        os.remove(flag)   # no cure: next run starts over
    return split_errors(out2, rc, fb, start, ck, log, one and (base, binp, ver))


# ---- known errors: what the merge base already had, listed once per merge base
def error_row(line, d, top):
    """(file, TS code, text, place) of a tsc error line, paths from the git top (worktrees share the list); None: no error line."""
    m = re.match(r'^(?P<f>.+?)\((?P<at>\d+,\d+)\): error (?P<c>TS\d+): (?P<t>.*)$', line)
    if not m:
        return None
    here = lambda s: s.replace('\\', '/').lower().replace(osp.abspath(top).replace('\\', '/').lower(), '.').strip()   # noqa: E731
    return here(osp.abspath(osp.join(d, m['f']))), m['c'], here(m['t']), m['at']


def new_errors(lines, rows, d, top, changed):
    """The lines whose error is not in rows: by text (an edit above moves an old one), else by place in a file as it was (tsc prints types in the text)."""
    left, rest, new = Counter(tuple(r) for r in rows), [], []
    texts = {}
    for r in left.elements():
        texts.setdefault(r[:3], []).append(r)
    for l in lines:
        k = error_row(l, d, top)
        same = texts.get(k[:3]) or []
        if same:
            left[same.pop(same.index(k) if k in same else 0)] -= 1
        else:
            rest.append((l, k))
    for l, k in rest:
        old = next((r for r, n in left.items() if n > 0 and (r[0], r[1], r[3]) == (k[0], k[1], k[3])), None) if k[0] not in changed else None
        if old:
            left[old] -= 1
        else:
            new.append(l)
    return new


def known_errors(d, top, config, binp, ignore, log):
    """error_row list of the merge base; 3 = the gate did not start it; None = no list."""
    from crafty.lib.check import merge_base
    from crafty.lib.gate import gate
    sha = merge_base(d)
    if not sha or not binp:
        return None
    ts_dir = osp.join(osp.dirname(osp.dirname(binp)), 'typescript')
    tool, rel = osp.join(osp.dirname(osp.dirname(osp.abspath(__file__))), 'ts-errors.js'), osp.relpath(config, top)
    installed = [read_text(osp.join(x, 'node_modules', n)) or '' for x in paths.walk_up(d, top) for n in ('.package-lock.json', '.yarn-integrity', '.yarn-state.yml', '.modules.yaml')]
    key = cs.hash12('|'.join(str(x) for x in ('place', sha, rel, ignore, osp.realpath(ts_dir), osp.getmtime(tool), *installed)))
    folder = paths.kit_path('tsbuild', create=True)
    kept = osp.join(folder, f'known-{key}.json')
    rows = read_json(kept)
    if not isinstance(rows, list):
        print(f'[check] typecheck: listing the errors {sha[:10]} (merge base) already had, once per merge base')
        lst = osp.splitext(log)[0] + '-known.log'
        rc = gate(cmd=f'node "{tool}" "{ts_dir}" "{config}" {sha} {ignore or ""} > "{lst}" 2>&1', dir=d)
        lines = (read_text(lst) or '').splitlines()
        if rc or not lines or not lines[-1].startswith('TS-ERRORS '):
            print('\n'.join(lines[-5:]))
            return 3 if rc == 3 else None
        rows = [k for k in (error_row(l, d, top) for l in lines) if k]
        write_atomic(kept, json.dumps(rows))
        for f in sorted(glob.glob(osp.join(folder, 'known-*.json')), key=osp.getmtime, reverse=True)[20:]:
            with contextlib.suppress(OSError):
                os.remove(f)
    return rows


# ---- split errors: a huge baseline (node_modules mismatch) is UNRUN, not a pass
def split_errors(out2, rc, gate_cmd, since, ck, log, project=None):
    """Errors in changed files (or config) fail, and so does one elsewhere the merge base did not have; project: (tsconfig, tsc, ignoreDeprecations)."""
    from crafty.lib.check import _lines, changed_files, merge_base, wt_target
    from crafty.lib.wt_pool import DEP_LOCKS
    d = ck['dir']
    changed = {f.lower() for f in changed_files(d)}
    mine, mine_n, base_n, base_files, cur, blocks, others = [], 0, 0, set(), None, 0, []
    for l in out2:
        m = re.match(r'^(?P<f>.+?)\(\d+,\d+\): error TS(?P<code>\d+)', l) or re.match(r'^error TS(?P<code>\d+)', l)
        if m:
            blocks += 1
            f = m.groupdict().get('f')
            cfg = not f or re.match(r'^[56]\d{3}$', m.group('code')) or m.group('code') == '18003'
            full = osp.abspath(osp.join(d, f)).lower() if f else None
            if cfg or full in changed:
                cur, mine_n = 'mine', mine_n + 1
            else:
                cur, base_n = 'base', base_n + 1
                base_files.add(full)
                others.append(l)
        elif not (cur and re.match(r'^\s', l)):
            cur = None
        if cur == 'mine':
            mine.append(l)
    for l in mine:
        print(l)
    print(f'BASELINE: {base_n} errors outside your changed files ({len(base_files)} files; log: {log})')
    if mine_n:
        print(f'[check] typecheck: {mine_n} errors in your changed files (or config)')
        return 1
    if rc and (not blocks or rc not in (1, 2)):   # tsc ends 1 or 2 on errors: another code = killed
        for l in out2[-30:]:
            print(l)
        return rc
    unrun_above = params.num('check.typecheckUnrunAbove')
    if others:
        top = cs.git_top(d) or d
        known = known_errors(d, top, *project, log) if project else None
        if known == 3:
            return 3
        if known is None and base_n > unrun_above:
            tgt = wt_target(d) or '<target>'
            print(f"[check] typecheck UNRUN: {base_n} baseline errors (> {unrun_above:g}): the linked node_modules do not match this branch, real errors hide there. "
                  f"Say 'typecheck unrun' in the MR; the lead sets kit.local.json linkFromByTarget.{tgt} to a checkout with matching node_modules.")
            return 'unrun'
        if known is None:
            print(f"[check] typecheck UNRUN: no errors in your changed files, but the {base_n} errors in other files were NOT checked: the merge base's own errors could not be listed (above). Say 'typecheck unrun' in the MR.")
            return 'unrun'
        touched = _lines(top, '-c', 'core.quotePath=false', 'diff', '--name-only', merge_base(d))
        new = new_errors(others, known, d, top, {f'./{f}'.lower() for f in touched})
        if new:
            print('\n'.join(new))
            print(f'[check] typecheck: {len(new)} new errors in files you did not change (the merge base does not have them): your change breaks them')
            return 1
        if locks := [f for f in touched if osp.basename(f) in DEP_LOCKS]:   # the base's list is made with the packages installed now
            print(f"[check] typecheck UNRUN: {', '.join(locks)} changed: whether the new packages break other files was NOT checked ({base_n} errors there). Say 'typecheck unrun' in the MR.")
            return 'unrun'
        print(f'[check] typecheck: all {base_n} errors in other files are old (the merge base has them too)')
    if rc and gate_cmd:
        gate_sample_ok(gate_cmd, since)
    return 0


# ---- gate sample: the fallback's failed run was a baseline: its history sample counts as ok
def gate_sample_ok(gate_cmd, since):
    """Set-GateSampleOk."""
    from _kit import gate as G
    hf = osp.join(G.gate_ledger(), 'history.json')
    if not osp.exists(hf):
        return
    pre = gate_cmd[:60]
    frm = since.astimezone(dt.timezone.utc) - dt.timedelta(seconds=params.num('gate.sampleSlackSec'))
    try:
        with G.gate_mutex(60):
            h = read_json(hf)
            if not isinstance(h, dict):
                return
            best, best_at = None, None
            for v in h.values():
                for s in v if isinstance(v, list) else [v]:
                    if not isinstance(s, dict) or s.get('ok') or not s.get('at') or not str(s.get('cmd') or '').startswith(pre):
                        continue
                    at = clock.parse(s['at'], naive=True)
                    at = at.astimezone(dt.timezone.utc) if at else None
                    if at and at >= frm and (best_at is None or at > best_at):
                        best, best_at = s, at
            if best:
                best['ok'] = best['baseline'] = True
                write_atomic(hf, json.dumps(h, indent=2))
    except (TimeoutError, OSError, ValueError):
        pass
