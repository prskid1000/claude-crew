"""crafty.py: crafty commands (SKILL.md steps 1-8). python -X utf8 <kit>/kitlib/crafty/crafty.py <verb> [args]
A verb maps to 'crafty.lib.<module>:<function>'. Flags, stdout lines and exit codes match the former crafty entry.
Exit codes: 0 ok · 1 problem · 2 usage.
"""
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if __name__ == 'crafty':   # imported by name, this folder first on sys.path: also the package (crafty.lib loads); the caller's sys.path kept
    __path__ = [_HERE]
    sys.path.append(os.path.dirname(_HERE))
else:
    sys.path[0] = os.path.dirname(_HERE)   # kitlib/: _kit + crafty.lib, never this folder
from _kit import cli

VERBS = {v: 'pending:crafty' for v in ('wt', 'scope', 'stack', 'check', 'gate', 'tracker', 'prior', 'pipes', 'host', 'guard', 'dir', 'checkpoint',
                                       'runtime', 'local', 'phase', 'diff', 'env')}
VERBS['dir'] = 'crafty.lib.dirs:dir_'   # the first ported verb: the pattern every porter follows
VERBS['checkpoint'] = 'crafty.lib.checkpoint:checkpoint'
VERBS['host'] = 'crafty.lib.host:host'
VERBS['env'] = '_kit.private_files:env_'
VERBS['scope'] = 'crafty.lib.scope:scope'
VERBS['diff'] = 'crafty.lib.diff_parts:diff'
VERBS['stack'] = 'crafty.lib.stack:stack'
VERBS['gate'] = 'crafty.lib.gate:gate'
VERBS['pipes'] = 'crafty.lib.pipes:pipes'
VERBS['prior'] = 'crafty.lib.prior:prior'
VERBS['runtime'] = 'crafty.lib.runtimes:runtime'
VERBS['local'] = 'crafty.lib.local_model:local'
VERBS['wt'] = 'crafty.lib.wt:wt'
VERBS['check'] = 'crafty.lib.check:check'
VERBS['guard'] = 'crafty.lib.guard:guard'
VERBS['tracker'] = 'crafty.lib.tracker_verb:tracker_'
VERBS['phase'] = 'crafty.lib.phase_steps:phase'

if __name__ == '__main__':
    sys.exit(cli.dispatch('crafty.py', VERBS, sys.argv[1:], __doc__))
