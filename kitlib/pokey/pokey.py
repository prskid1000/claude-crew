"""pokey.py: pokey commands (SKILL.md tester steps 1-6, lead L1-L3). python -X utf8 <kit>/kitlib/pokey/pokey.py <verb> [args]
A verb maps to 'pokey.lib.<module>:<function>'. Flags, stdout lines and exit codes match the former pokey entry (kitlib/tests/compare).
Exit codes: 0 ok · 1 problem · 2 usage, api NO-USER · 3 seat ALREADY · 4 seat still waiting.
"""
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if __name__ == 'pokey':   # imported by name, this folder first on sys.path: also the package (pokey.lib loads); the caller's sys.path kept
    __path__ = [_HERE]
    sys.path.append(os.path.dirname(_HERE))
else:
    sys.path[0] = os.path.dirname(_HERE)   # kitlib/: _kit + pokey.lib, never this folder
from _kit import cli

VERBS = {'deployed': 'pokey.lib.deployed:deployed', 'annotate': 'pokey.lib.annotate:annotate_verb', 'evidence': 'crafty.lib.video:evidence',
         'ui': 'pokey.lib.ui:ui'}
VERBS.update({'seat': 'pokey.lib.seat:seat', 'api': 'pokey.lib.api:api', 'user': 'pokey.lib.users:user', 'results': 'pokey.lib.results:results',
              'retest': 'pokey.lib.retest:retest', 'lead-notes': 'pokey.lib.lead_notes:lead_notes'})
VERBS.update({'finalize': 'pokey.lib.finalize:finalize', 'prepare': 'pokey.lib.prepare:prepare'})

if __name__ == '__main__':
    sys.exit(cli.dispatch('pokey.py', VERBS, sys.argv[1:], __doc__))
