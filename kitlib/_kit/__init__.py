"""_kit: the kit's shared Python core (design: .state/plans/kit-py-design.md).

Modules (import what you use; nothing loads at import time beyond kit.example.json _paths):
  paths.py    kit_path, runtime_dir, kit_stamp, slug, task_file, checkpoint_file, common_dir, main_clone
  jsonio.py   read_text, read_json, write_atomic, locked, lock_held, read_state, write_state, update_task_index
  config.py   merge_config, cfg_at, set_cfg_at, layers, resolve_config, setting, value, conf, split_list
  log.py      mask, log_file, who, write_log, read_log
  cli.py      dispatch, run_verb, stop (the Invoke-KitVerb flag parser, exit codes 0 ok / 1 crash / 2 usage)
  proc.py     run_exe, which, python_exe, pid_start, holder, pid_alive
  adapters.py register, invoke, has_cap (kind -> name -> verb)
Areas (each def's docstring names its old function, e.g. Get-KitStamp):
  tracker.py (+ prior, ask bugs), host.py (+ git fetch), leases.py (holders, pauses, beats), gate.py (memory gate, GPU, named
  locks), os_.py, net.py, status.py, markdown.py, decisions.py, params.py
  Get-KitProps / Get-KitMember / Set-KitProp: plain dict access (d.get(k)); Get-KitStamp: paths.kit_stamp;
  Invoke-KitExe: proc.run_exe; Get-Python: proc.python_exe; Test-KitPid: proc.pid_alive; Stop-KitProcessTree: proc.kill_tree
Vendors: _kit/vendors/<kind>_<name>.py register themselves (adapters.register) when adapters.load() imports them.
Tests: kitlib/tests/core/test_<module>.py (core/test_config.py: config, paths, jsonio, log).
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Import side effect: proc.hide_console_children (Windows: no child of a console-less kit process opens a window).
"""
from .proc import hide_console_children

hide_console_children()
