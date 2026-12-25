"""crafty stack: detect project build / test / run commands up to the git root;
.claude-stack.json overrides (stack, commands, deps). Presets: crafty.lib.stack_presets (core first, then stack.presets).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library); the verb returns 0 ok, a FAILED stop = 1.

Sections: L20-54 get_stack · L57-71 find_stack · L74-94 stack"""
import json, os
import os.path as osp

from _kit import adapters
from _kit.config import effective
from _kit.jsonio import read_json
from _kit.paths import walk_up
from _kit.proc import run_exe
from _kit import cli
from crafty.lib.stack_presets import has

KEYS = ('compile', 'typecheck', 'lint', 'test', 'e2e', 'build', 'format', 'run')


def get_stack(d):
    """One folder -> {stack, dir, deps, commands} or None; raises when a build file has no preset."""
    c = dict.fromkeys(KEYS)
    # stack.presets (owner dec-kit-ask-6): unset = all; a list = the allowed preset names (a stack name such as go, or an adapter
    # name; 'presets' = every built-in one); false / [] = none
    on = (effective().get('stack') or {}).get('presets')   # null = unset = all (setting() reads [] as None too)
    names = {str(x) for x in on} if isinstance(on, list) else {on} if isinstance(on, str) else set()
    raw = on is not None
    det, s = {'dir': d, 'commands': c, 'deps': []}, None
    reg = adapters.ADAPTERS.get('stack', {})
    order = [(k, v) for k, v in reg.items() if k == 'core'] + [(k, v) for k, v in reg.items() if k != 'core' and v and (not raw or names)]
    for k, plugin in order:
        if not s:
            s = plugin['detect'](det)
            if s and raw and k != 'core' and not names & {k, s}:
                s = None   # a preset the list does not allow: its commands go too
                c.update(dict.fromkeys(KEYS))
                det['deps'] = []
    deps = list(det['deps'])
    ovr = read_json(osp.join(d, '.claude-stack.json'))
    if not isinstance(ovr, dict) and osp.exists(osp.join(d, '.claude-stack.json')):
        raise LookupError(f"stack: {osp.join(d, '.claude-stack.json')} is no JSON object: fix it (its commands are not used)")
    if not s and not (ovr or {}).get('stack') and (has(d, 'build.gradle', 'build.gradle.kts', 'settings.gradle*')
                                                   or has(d, '*.sln', '*.csproj', '*.fsproj', 'go.mod', 'Cargo.toml', 'CMakeLists.txt', 'Makefile')):
        raise LookupError(f'stack: no preset detects {d} (a .claude-stack.json sets one; skills/crafty/references/configuration.md)')
    if not s and not (ovr or {}).get('stack'):   # an override's stack alone counts
        return None
    if ovr:
        if ovr.get('stack'):
            s = ovr['stack']
        for k, v in (ovr.get('commands') or {}).items():
            c[k] = v
        if ovr.get('deps'):
            deps = list(ovr['deps']) if isinstance(ovr['deps'], list) else [ovr['deps']]
    return {'stack': s, 'dir': d, 'deps': deps, 'commands': c}


def find_stack(d):
    """The nearest stack from d up to the git root (a file: its folder); raises when none."""
    import crafty.lib.stack_presets   # noqa: F401  registers core + presets
    d = osp.abspath(d)
    if osp.isfile(d):
        d = osp.dirname(d)
    if not osp.exists(d):
        raise FileNotFoundError(f"Cannot find path '{d}' because it does not exist.")
    top = run_exe('git', ['-C', d, 'rev-parse', '--show-toplevel'], timeout=20).out.strip()   # param-ok: hang bound
    hit = None
    for x in walk_up(d, top or d):   # no git root: d alone
        hit = get_stack(x)
        if hit:
            break
    return hit, d


def stack(*, dir='', json_: bool = False):
    """Detect and print stack metadata and step commands for dir (or cwd)."""
    from crafty.lib.check import no_checks
    if nc := no_checks(dir or os.getcwd()):   # repos[].checks none: no commands, never a failure
        hit = {'stack': 'none', 'dir': dir or os.getcwd(), 'deps': [], 'commands': dict.fromkeys(KEYS)}
        print(json.dumps(hit, indent=2) if json_ else f'stack: none   dir: {hit["dir"]} (repos[].checks is none for {nc})')
        return 0
    try:
        hit, d = find_stack(dir or os.getcwd())
    except (LookupError, FileNotFoundError) as e:
        cli.fail('Stack', str(e))
    if not hit:
        cli.fail('Stack', f'No known stack under {d} (up to the git root): add a .claude-stack.json')
    if json_:
        print(json.dumps(hit, indent=2, ensure_ascii=False))
    else:
        print(f"stack: {hit['stack']}   dir: {hit['dir']}")
        for k, v in hit['commands'].items():
            if v:
                print(f'  {k:<9} {v}')
    return 0
