"""Forwarder (kitty-split, 2026-12-04): this entry moved to <kit>/kitlib/bossy/bossy.py; live sessions, hooks and git filters still call the old path.
Usage: python -X utf8 <this file> <args>: runs <kit>/kitlib/bossy/bossy.py with the same args. Exit codes: the new entry's.
Removed once no session started before the split runs and no durable heartbeat cron names this path (kitbag.py migrate rewrites
the git filter; SETUP.md "Wiring"; test_gate_os_leases.py runs it)."""
import os.path as osp, runpy, sys

NEW = osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), *'kitlib/bossy/bossy.py'.split('/'))
sys.argv[0], sys.path[0] = NEW, osp.dirname(NEW)   # as if run directly: the script's own folder first
runpy.run_path(NEW, run_name='__main__')
