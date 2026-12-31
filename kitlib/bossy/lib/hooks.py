"""Hook points: a verb calls run(point, **kw); each target 'module:function' adds its lines or flags.
The targets are listed here (no discovery by name), so a verb imports only
the modules of its own hook point. Append-only table: each porter adds its own targets to a point (never reorders others').
A broken hook never takes the verb down: its error goes to stderr as 'hook <target>: <error>', in a sweep to a WATCH too.
Usage: from bossy.lib import hooks; for x in hooks.run('supervise_flags', auto_fix=True, pending=pd): ...
Exit codes: none (library).
Sections: L10-96 table · L99-150 run"""
import contextlib, functools, importlib, sys

# ---- table: point (ps1 prefix) -> targets in call order (ps1: Get-Command order = function name order)
HOOKS = {
    'board_lines': [            # extra lines after board beat
        'bossy.lib.supervise_resources:board_lines_resources',
    ],
    'lease_lines': [
        'bossy.lib.supervise_resources:lease_lines_resources',
    ],
    'close_finished_runs': [
        'bossy.lib.stop:close_finished_runs',
        'bossy.lib.outcomes:close_finished_runs_rows',
    ],
    'track_rollup': [
        'bossy.lib.task_rollup:track_rollup_hook',
    ],
    'supervise_prefetch': [
        'bossy.lib.kit_admin:supervise_prefetch_state_lint',
        'bossy.lib.localenv_supervise:supervise_prefetch_local_env',
        'bossy.lib.storage:supervise_prefetch_proc_starts',
        'crafty.lib.process_gates:start_supervise_prefetch_qa_bugs',
        'bossy.lib.orphans:supervise_prefetch_orphans',
    ],
    'supervise_guard': [        # resource rows
        '_kit.gate:supervise_guard_gpu',
        'bossy.lib.localenv_supervise:supervise_guard_local_env',
        'crafty.lib.video:supervise_guard_local_ai',
        'bossy.lib.supervise_flags:supervise_guard_resources',
        'crafty.lib.runtimes:supervise_guard_runtimes',
        'bossy.lib.supervise_shells:supervise_guard_shells',
    ],
    'supervise_flags': [        # ACT / WATCH / INFO flags
        'bossy.lib.outcomes:supervise_flags_area_tasks',
        'bossy.lib.usage_context:supervise_flags_context',
        'bossy.lib.supervise_resources:supervise_flags_dash',
        'bossy.lib.deploy_supervise:supervise_flags_deploys',
        'bossy.lib.supervise_stats:supervise_flags_faults',
        'bossy.lib.supervise_flags:supervise_flags_kit_todo',
        'bossy.lib.localenv_supervise:supervise_flags_local_env',
        'bossy.lib.kit_admin:supervise_flags_mirror',
        'bossy.lib.land_jobs:supervise_flags_jobs',
        'bossy.lib.budget:supervise_flags_model_override',
        'bossy.lib.orphans:supervise_flags_orphans',
        'bossy.lib.outcomes:supervise_flags_outcomes',
        'bossy.lib.supervise_stats:supervise_flags_parity',
        'bossy.lib.testplan:supervise_flags_plan',
        'crafty.lib.process_gates:supervise_flags_precommit_strict',
        'bossy.lib.supervise_flags:supervise_flags_prior',
        'bossy.lib.storage:supervise_flags_proc_starts',
        'bossy.lib.release_cleanup:supervise_flags_scratch',
        'bossy.lib.kit_admin:supervise_flags_settings',
        'bossy.lib.kit_admin:supervise_flags_state_lint',
        'bossy.lib.task_clock:supervise_flags_task_clock',
        'bossy.lib.usage:supervise_flags_usage_limit',
        'bossy.lib.waits:supervise_flags_waits',
        'bossy.lib.supervise_stats:supervise_flags_writes',
    ],
    'health_lines': [           # SessionStart health lines
        'bossy.lib.kit_admin:health_lines_audit',
        'bossy.lib.supervise_resources:health_lines_dash',
        'bossy.lib.kit_admin:health_lines_full_tests',
        'bossy.lib.kit_admin:health_lines_mirror',
        'bossy.lib.kit_admin:health_lines_org',
        'bossy.lib.orphans:health_lines_orphans',
        'crafty.lib.process_gates:health_lines_precommit_strict',
        'bossy.lib.setup_check:health_lines_setup',
        'bossy.lib.wake:health_lines_wake',
    ],
    'cleanup': [
        'bossy.lib.compact:cleanup_record',
        'bossy.lib.release_cleanup:cleanup_agent_dirs',
        'bossy.lib.release_cleanup:cleanup_locks',
        'bossy.lib.release_cleanup:cleanup_resources',
        'bossy.lib.storage:cleanup_scratch',
        'bossy.lib.storage:cleanup_seat_logins',
        'bossy.lib.release_cleanup:cleanup_task_files',
    ],
    'setup_lines': [
        'bossy.lib.kit_admin:setup_lines_browser',
        'bossy.lib.kit_admin:setup_lines_org',
    ],
    'register_session': ['bossy.lib.sessions:register_session'],
    'sessions_line': ['bossy.lib.sessions:format_sessions_line'],
    'os_beat_health': ['bossy.lib.os_timer:os_beat_health'],
    'cpu_groups': ['bossy.lib.localenv_supervise:cpu_groups_local_env'],
    'status_waits': ['bossy.lib.localenv_supervise:status_wait_local_env'],  # [{agent, why, at, next}]
    'disk_writer': [],                                                    # none today
}


# ---- run: call each target; flatten what it returns (None = nothing, a list / generator = its items)
def _broken(t, e):
    with contextlib.suppress(OSError, ValueError):   # the server's sweep child: its stderr pipe dies with a restarted server (Errno 22)
        print(f'hook {t}: {type(e).__name__}: {e}', file=sys.stderr)


def _raise(e):
    raise e


def targets(point):
    """The callables of a point; one that does not load raises its error when run calls it, the others still run."""
    out = []
    for t in HOOKS.get(point, []):
        mod, _, name = t.partition(':')
        try:
            out.append((t, getattr(importlib.import_module(mod), name)))
        except Exception as e:   # noqa: BLE001 (a syntax error in one module too)
            out.append((t, functools.partial(_raise, e)))
    return out


def run(point, sweep=None, **kw):
    """every target of point with kw (a target takes only the keywords it declares); results in order."""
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
            r = list(r) if inspect.isgenerator(r) else r   # its body runs here: its crash is caught too
        except Exception as e:   # a broken hook must not take every verb down
            _broken(t, e)
            if getattr(sweep, 'cur', ''):   # what its section had open is unknown
                sweep.failed.add(sweep.cur)
            if sweep is not None:   # 12-26: the deploy check died every sweep, its flags just stayed away
                sweep.flag('WATCH', f'sweep check {t} failed, its flags are missing: {type(e).__name__}: {e}', 'kitty kind fix.')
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
