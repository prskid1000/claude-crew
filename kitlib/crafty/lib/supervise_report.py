"""supervise_report (crafty): moved to bossy/lib/supervise_report.py (KA8-73b); crafty callers (checkpoint, gate, guard, runtimes, wt_pool)
reach its names here on first use. Usage: from crafty.lib import supervise_report (no CLI). Exit codes: none (library)."""
import importlib

_MOVED = {
    'bossy.lib.supervise_report': ('acked', 'find_transcript', 'flag_groups', 'flag_key', 'format_supervise_out', 'inbox_file', 'report_data',
        'send_board_msg', 'show_gate_inbox', 'show_verb_inbox', 'status_rows'),
}


def __getattr__(name):
    """old `crafty.lib.supervise_report.<name>` callers keep working."""
    for mod, names in _MOVED.items():
        if name in names:
            return getattr(importlib.import_module(mod), name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
