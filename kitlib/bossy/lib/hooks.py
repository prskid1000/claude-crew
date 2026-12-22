"""Hook points (bossy.py Invoke-KitHooks): a verb calls run(point, **kw); each target 'module:function' adds its lines or flags.
The targets are listed here (no discovery by name), so a verb imports only
the modules of its own hook point. Append-only table: each porter adds its own targets to a point (never reorders others').
A broken hook never takes the verb down: its error goes to stderr as 'hook <target>: <error>' (as a broken adapter did).
Usage: from bossy.lib import hooks; for x in hooks.run('supervise_flags', auto_fix=True, pending=pd): ...
Exit codes: none (library).
Sections: L10-93 table · L96-136 run"""
import contextlib, importlib, sys

# ---- table: point (ps1 prefix) -> targets in call order (ps1: Get-Command order = function name order)
HOOKS = {
    'board_lines': [            # Get-KitBoardLines*: extra lines after board beat
        'bossy.lib.supervise_resources:board_lines_resources',
    ],
    'recover_lines': [          # Get-KitRecoverLines*
        'bossy.lib.supervise_resources:recover_lines_resources',
    ],
    'close_finished_runs': [    # Close-KitFinishedRuns*
        'bossy.lib.supervise_resources:close_finished_runs',
        'bossy.lib.outcomes:close_finished_runs_rows',
    ],
    'track_rollup': [           # Invoke-KitTrackRollup*
        'bossy.lib.task_rollup:track_rollup_hook',
    ],
    'supervise_prefetch': [     # Start-KitSupervisePrefetch*
        'bossy.lib.kit_admin:supervise_prefetch_state_lint',
        'bossy.lib.localenv_supervise:supervise_prefetch_local_env',
        'bossy.lib.storage:supervise_prefetch_proc_starts',
        'crafty.lib.process_gates:start_supervise_prefetch_qa_bugs',
    ],
    'supervise_guard': [        # Get-KitSuperviseGuard*: resource rows
        '_kit.gate:supervise_guard_gpu',
        'bossy.lib.localenv_supervise:supervise_guard_local_env',
        'crafty.lib.video:supervise_guard_local_ai',
        'bossy.lib.supervise_resources:supervise_guard_resources',
        'crafty.lib.runtimes:supervise_guard_runtimes',
        'bossy.lib.supervise_resources:supervise_guard_shells',
    ],
    'supervise_flags': [        # Get-KitSuperviseFlags*: ACT / WATCH / INFO flags
        'bossy.lib.outcomes:supervise_flags_area_tasks',
        'bossy.lib.usage:supervise_flags_context',
        'bossy.lib.supervise_resources:supervise_flags_dash',
        'bossy.lib.deploys:supervise_flags_deploys',
        'bossy.lib.supervise_stats:supervise_flags_faults',
        'bossy.lib.supervise_resources:supervise_flags_kit_todo',
        'bossy.lib.localenv_supervise:supervise_flags_local_env',
        'bossy.lib.kit_admin:supervise_flags_mirror',
        'bossy.lib.usage:supervise_flags_model_override',
        'bossy.lib.orphans:supervise_flags_orphans',
        'bossy.lib.outcomes:supervise_flags_outcomes',
        'bossy.lib.supervise_stats:supervise_flags_parity',
        'bossy.lib.testplan:supervise_flags_plan',
        'crafty.lib.process_gates:supervise_flags_precommit_strict',
        'bossy.lib.supervise_resources:supervise_flags_prior',
        'bossy.lib.storage:supervise_flags_proc_starts',
        'bossy.lib.supervise_resources:supervise_flags_scratch',
        'bossy.lib.kit_admin:supervise_flags_settings',
        'bossy.lib.kit_admin:supervise_flags_state_lint',
        'bossy.lib.task_clock:supervise_flags_task_clock',
        'bossy.lib.usage:supervise_flags_usage_limit',
        'bossy.lib.waits:supervise_flags_waits',
        'bossy.lib.supervise_stats:supervise_flags_writes',
    ],
    'health_lines': [           # Get-KitHealthLines*: SessionStart health lines
        'bossy.lib.kit_admin:health_lines_audit',
        'bossy.lib.supervise_resources:health_lines_dash',
        'bossy.lib.kit_admin:health_lines_full_tests',
        'bossy.lib.kit_admin:health_lines_mirror',
        'bossy.lib.kit_admin:health_lines_org',
        'bossy.lib.orphans:health_lines_orphans',
        'crafty.lib.process_gates:health_lines_precommit_strict',
        'bossy.lib.setup_check:health_lines_setup',
    ],
    'cleanup': [                # Invoke-KitCleanup*
        'bossy.lib.supervise_resources:cleanup_agent_dirs',
        'bossy.lib.supervise_resources:cleanup_locks',
        'bossy.lib.supervise_resources:cleanup_resources',
        'bossy.lib.storage:cleanup_scratch',
        'bossy.lib.storage:cleanup_seat_logins',
        'bossy.lib.supervise_resources:cleanup_task_files',
    ],
    'setup_lines': [            # Get-KitSetupLines*
        'bossy.lib.kit_admin:setup_lines_browser',
        'bossy.lib.kit_admin:setup_lines_org',
    ],
    'register_session': ['bossy.lib.sessions:register_session'],          # Register-KitSession
    'sessions_line': ['bossy.lib.sessions:format_sessions_line'],         # Format-KitSessionsLine
    'os_beat_health': ['bossy.lib.os_timer:os_beat_health'],              # Get-KitOsBeatHealth
    'pause': ['bossy.lib.localenv_supervise:pause_local_env'],            # Invoke-KitPause*
    'cpu_groups': ['bossy.lib.localenv_supervise:cpu_groups_local_env'],  # Get-KitCpuGroups*
    'status_waits': ['bossy.lib.localenv_supervise:status_wait_local_env'],  # Get-KitStatusWait*: [{agent, why, at, next}]
    'disk_writer': [],                                                    # Stop-KitDiskWriter* (none today)
}


# ---- run: call each target; flatten what it returns (None = nothing, a list / generator = its items)
def targets(point):
    """The callables of a point that import today (a module not ported yet is skipped silently)."""
    out = []
    for t in HOOKS.get(point, []):
        mod, _, name = t.partition(':')
        try:
            fn = getattr(importlib.import_module(mod), name, None)
        except ImportError:
            fn = None
        if fn:
            out.append((t, fn))
    return out


def run(point, sweep=None, **kw):
    """Invoke-KitHooks: every target of point with kw (a target takes only the keywords it declares); results in order."""
    import inspect
    res = []
    for t, fn in targets(point):
        if sweep is not None:
            with contextlib.suppress(Exception):
                sweep.phase(t)
        try:
            ps = inspect.signature(fn).parameters
            a = kw if any(p.kind == p.VAR_KEYWORD for p in ps.values()) else {k: v for k, v in kw.items() if k in ps}
            r = fn(**a)
        except Exception as e:   # a broken hook must not take every verb down
            with contextlib.suppress(OSError, ValueError):   # the server's sweep child: its stderr pipe dies with a restarted server (Errno 22)
                print(f'hook {t}: {type(e).__name__}: {e}', file=sys.stderr)
            continue
        if r is None:
            continue
        if isinstance(r, (str, bytes, dict)):
            res.append(r)
        else:
            try:
                res.extend(r)
            except TypeError:
                res.append(r)
    return res
