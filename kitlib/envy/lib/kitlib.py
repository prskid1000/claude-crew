"""envy lane names (wt_pool adapters) and small output helpers; params, leases and JSON files come from _kit.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library).
Sections: L10-27 lanes · L30-39 output"""
import json
import os.path as osp

from _kit import config


# ---- lanes: lib/wt_pool.py names, from the crafty port (one copy)
from crafty.lib.wt_pool import BIRDS, bird_name, lane_branch, lane_map, lane_row, lane_slug, match_dep_store, pool_label  # noqa: E402,F401


def lane_ids():
    return str(config.setting('localEnv.laneIds', '') or '')


def lane_worktree(lane, checkout, old=False, new=False):
    """Return lane worktree path (<worktreeRoot>/lane-<slug>-<repo>), falling back to legacy naming while present."""
    rt = config.conf().worktree_roots[0]
    lf = osp.basename(str(checkout).rstrip('\\/'))
    nw = osp.join(rt, f'lane-{lane_slug(lane)}-{lf}')
    lr = lane_row(lane)
    ow = osp.join(rt, f"lane-{lr['bird']}-{lf}" if lr else f'localenv-{lane}-{lf}')
    if new:
        return nw
    return ow if old or (not osp.exists(nw) and osp.exists(osp.join(ow, '.git'))) else nw


# ---- output: compact JSON, warnings
def compress(o):
    """Serialize o as compact single-line JSON."""
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'), default=str)


def warn(msg):
    """Print 'WARNING: <msg>' to stderr."""
    import sys
    print(f'WARNING: {msg}', file=sys.stderr)
