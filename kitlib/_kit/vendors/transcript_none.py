"""Transcript adapter 'none' (a tool without readable agent transcripts): no root, no last, no agent meta; registers itself
when adapters.load('transcript', 'none') imports it.
Usage: imported by _kit.adapters.load (no CLI). Exit codes: none (library)."""
from .. import adapters

adapters.register('transcript', 'none', {'caps': {'agentMeta': False}, 'root': lambda a, v: None, 'last': lambda a, v: None, 'first': lambda a, v: '', 'feed': lambda a, v: a['state'], 'thinks': lambda a, v: False})
