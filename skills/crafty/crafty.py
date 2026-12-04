"""crafty.py: crafty commands (SKILL.md steps 1-8). python -X utf8 <kit>/skills/crafty/crafty.py <verb> [args]
Port of crafty.py in progress (.state/plans/kit-py-design.md): a verb maps to 'crafty.lib.<module>:<function>' once ported,
'pending:<area>' until then (exit 2). Flags, stdout lines and exit codes match crafty.py (tests/py/compare).
Exit codes: 0 ok · 1 problem · 2 usage.
"""
import os, sys

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # skills/: _kit + crafty.lib, never this folder
from _kit import cli

VERBS = {v: 'pending:crafty' for v in ('wt', 'scope', 'stack', 'check', 'gate', 'tracker', 'prior', 'pipes', 'host', 'guard', 'dir', 'checkpoint',
                                       'runtime', 'local')}
VERBS['dir'] = 'crafty.lib.dirs:dir_'   # the first ported verb: the pattern every porter follows
VERBS['checkpoint'] = 'crafty.lib.checkpoint:checkpoint'
VERBS['host'] = 'crafty.lib.host:host'
VERBS['scope'] = 'crafty.lib.scope:scope'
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

if __name__ == '__main__':
    sys.exit(cli.dispatch('crafty.py', VERBS, sys.argv[1:], __doc__))
