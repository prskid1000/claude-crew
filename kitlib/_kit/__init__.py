"""_kit: the kit's shared Python core (design: .state/plans/kit-py-design.md).

Modules (import what you use; nothing loads at import time beyond kit.example.json _paths):
  paths.py    kit_path, runtime_dir, kit_stamp, slug, task_file, checkpoint_file, common_dir, main_clone
  jsonio.py   read_text, read_json, read_jsonl, compact, member, write_atomic, read_state, write_state, update_task_index
  locks.py    locked, lock_held
  config.py   merge_config, cfg_at, set_cfg_at, layers, resolve_config, setting, value, conf, split_list, example, manifest,
              crew_rx, repos, repo_row, kit_branch, tracker_type, report_type, claude_project_dir
  log.py      mask, log_file, who, write_log, read_log, ALL
  cli.py      dispatch, run_verb, stop (CLI flag parser and runner; exit codes: 0 ok / 1 crash / 2 usage)
  proc.py     run_exe, which, python_exe, pid_start, holder, pid_alive, kill_tree
  adapters.py register, invoke, has_cap (kind -> name -> verb)
Key domains:
  tracker.py (+ prior, ask bugs), host.py (+ git fetch), leases.py (holders, pauses, beats), gate.py (memory gate, GPU, named
  locks), os_.py, net.py, status.py, markdown.py, decisions.py, params.py
Vendors: _kit/vendors/<kind>_<name>.py register themselves (adapters.register) when adapters.load() imports them.
Tests: kitlib/tests/core/test_<module>.py (core/test_config.py: config, paths, jsonio, log).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Import side effects: bytecode goes to one shared folder, PYC (the main checkout's runtime path pyc, worktrees too, as the
hooks' -X pycache_prefix), when no prefix is set, children too (owner dec-turn-one; only _kit/__init__'s own .pyc stays beside it);
proc.hide_console_children (Windows: no child of a console-less kit process opens a window).
"""
import os
import sys

PY_MIN = (3, 12)   # README.md, SETUP.md and setup -Check name it too; an Exception, no exit: the guard hook turns it into its own block
if sys.version_info < PY_MIN:
    raise RuntimeError('the kit needs Python %d.%d+, this is %d.%d (%s): install it and put it first on PATH' % (*PY_MIN, *sys.version_info[:2], sys.executable))


def _shared_pyc():
    """The main checkout's runtime path pyc (no paths import yet): a worktree's .git file names <main>/.git/worktrees/<name>."""
    kit = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with open(os.path.join(kit, '.git'), encoding='utf-8') as h:
            gd = h.read().split('gitdir:', 1)[1].strip().replace('\\', '/')
        if '/.git/worktrees/' in gd:
            kit = gd.split('/.git/worktrees/')[0]
    except (OSError, IndexError):
        pass   # a main checkout (.git is a folder) or no git
    return os.path.normpath(os.path.join(kit, '.runtime', 'cache', 'pyc'))


PYC = _shared_pyc()
if not sys.pycache_prefix:   # before any kit import below
    sys.pycache_prefix = os.environ['PYTHONPYCACHEPREFIX'] = PYC

from .proc import hide_console_children  # noqa: E402

hide_console_children()
