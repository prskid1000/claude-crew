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
Import side effects: proc.hide_console_children (Windows: no child of a console-less kit process opens a window); bytecode goes to
the runtime path pyc when no prefix is set, children too (owner dec-turn-one: one shared folder, never __pycache__ beside kit sources).
"""
import os
import sys

from .proc import hide_console_children

hide_console_children()
if not sys.pycache_prefix:
    try:
        from . import paths
        sys.pycache_prefix = paths.kit_path('pyc')
        os.environ['PYTHONPYCACHEPREFIX'] = sys.pycache_prefix   # unset or empty here (sys.pycache_prefix was None)
    except Exception:   # noqa: BLE001 (a cache never stops the kit)
        pass
