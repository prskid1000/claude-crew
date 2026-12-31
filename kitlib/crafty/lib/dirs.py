"""crafty dir: create and print an agent's scratch/evidence folder or named file path inside it.
Usage: import from an entry or a lib module (no CLI). Exit codes: none (library)."""
import os
import os.path as osp
import sys
from typing import Literal

from _kit.cli import machine_level
from _kit.paths import kit_path, slug


def dir_(*, agent='', item='', kind: Literal['scratch', 'evidence'] = 'scratch', name='', level=''):
    """Ensure and print the target scratch or evidence folder (or file path if -Name is set)."""
    machine_level(level, 'artefact')
    if not (item if kind == 'evidence' else agent):
        print('usage: crafty.py dir -Agent <id> [-Item <task>] [-Name <file>] | -Kind evidence -Item <task> [-Agent <id>] [-Name <file>]', file=sys.stderr)   # stderr: $(...) never takes it for the path
        return 2
    d = osp.join(kit_path('evidence'), slug(item)) if kind == 'evidence' else osp.join(kit_path('agents'), slug(agent), slug(item) if item else '')
    os.makedirs(d, exist_ok=True)
    if name:
        print(osp.join(d, (f'{slug(agent)}-' if kind == 'evidence' and agent else '') + slug(name)))
    else:
        print(d.rstrip('\\/'))
    return 0
