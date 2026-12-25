"""crafty check -Step typecheck for tsc: TS5103 (TypeScript newer than the tsconfig) -> one
retry with a temp tsconfig (ignoreDeprecations); errors count only in changed files (+ config ones); baseline errors over check.typecheckUnrunAbove = UNRUN.
Usage: import from crafty.lib.check (no CLI). Exit codes: none (library); typecheck returns an exit code or 'unrun'.
Sections: L14-97 typecheck · L100-141 split errors · L144-172 gate sample
"""
import datetime as dt, glob, json, os, os.path as osp, re, time

from _kit import paths
from _kit.jsonio import read_json, read_text
from crafty.lib import check_stamps as cs
from _kit import clock, params


# ---- typecheck: tsc through the gate into its own log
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
    m = re.search(r'\s-p\s+"?([^"\s]+)"?', tc_cmd)
    base = osp.abspath(osp.join(d, m.group(1) if m else 'tsconfig.json'))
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
            if rc and n_err > params.num('check.typecheckUnrunAbove'):
                return split_errors(out, rc, None, None, ck, log)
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
    return split_errors(out2, rc, fb, start, ck, log)


# ---- split errors: a huge baseline (node_modules mismatch) is UNRUN, not a pass
def split_errors(out2, rc, gate_cmd, since, ck, log):
    """Split-TypecheckErrors: errors in changed files (or config) fail; the rest is BASELINE."""
    from crafty.lib.check import changed_files, wt_target
    d = ck['dir']
    changed = {f.lower() for f in changed_files(d)}
    mine, mine_n, base_n, base_files, cur, blocks = [], 0, 0, set(), None, 0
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
        elif not (cur and re.match(r'^\s', l)):
            cur = None
        if cur == 'mine':
            mine.append(l)
    for l in mine:
        print(l)
    print(f'BASELINE: {base_n} errors outside your changes ({len(base_files)} files; not failing; log: {log})')
    if mine_n:
        print(f'[check] typecheck: {mine_n} errors in your changed files (or config)')
        return 1
    if rc and (not blocks or rc not in (1, 2)):   # tsc ends 1 or 2 on errors: another code = killed
        for l in out2[-30:]:
            print(l)
        return rc
    unrun_above = params.num('check.typecheckUnrunAbove')
    if base_n > unrun_above:
        tgt = wt_target(d) or '<target>'
        print(f"[check] typecheck UNRUN: {base_n} baseline errors (> {unrun_above:g}): the linked node_modules do not match this branch, real errors hide there. "
              f"Say 'typecheck unrun' in the MR; the lead sets kit.local.json linkFromByTarget.{tgt} to a checkout with matching node_modules.")
        return 'unrun'
    if rc and gate_cmd:
        gate_sample_ok(gate_cmd, since)
    return 0


# ---- gate sample: the fallback's failed run was a baseline: its history sample counts as ok
def gate_sample_ok(gate_cmd, since):
    """Set-GateSampleOk."""
    from _kit import gate as G
    from _kit.jsonio import write_atomic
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
