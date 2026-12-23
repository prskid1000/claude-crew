"""supervise_report (crafty): moved to bossy/lib/supervise_report.py (KA8-73b); crafty callers (checkpoint, gate, guard, runtimes, wt_pool)
reach its names here on first use. Usage: from crafty.lib import supervise_report (no CLI). Exit codes: none (library)."""
import importlib

_MOVED = {
    'bossy.lib.supervise_report': (
        'RETRY_RX', '_ALIKE', '_ISet', '_JOIN_RX', '_PATH', '_PHASES', '_board_rows', '_ctime', '_dt', '_entry_argv', '_first', '_meta_type', '_mins',
        '_mtime', '_n1', '_now', '_opt', '_tail_lines', '_text', '_tok', 'ack_ref', 'ack_text', 'ack_whole', 'ack_wholes', 'acked', 'add_flag_ack',
        'alike_member', 'anomalies', 'as_list', 'background_call', 'board_agent', 'brief_alike', 'brief_paths', 'cell', 'checkpoint_now', 'config',
        'find_caller_session', 'find_transcript', 'flag_cells', 'flag_groups', 'flag_key', 'format_doc', 'format_doing', 'format_report',
        'format_supervise_out', 'group_problem', 'inbox_file', 'kst', 'lane_text', 'limit_cell', 'locked', 'md_cell', 'merged_at', 'msg_key',
        'msg_target', 'next_phase', 'num_text', 'param_obs', 'paths', 'pnum', 'read_inbox_new', 'read_json', 'read_state', 'read_tracking',
        'report_data', 'running_now', 's_', 'select_flags', 'send_board_msg', 'shell_cells', 'show_gate_inbox', 'show_verb_inbox', 'sorted_lists',
        'status_rows', 'sweep_call', 'sweep_mode', 'transcript_marker', 'transcript_sessions', 'write_atomic', 'write_state',
        'write_supervise_report'
    ),
}


def __getattr__(name):
    """old `crafty.lib.supervise_report.<name>` callers keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
