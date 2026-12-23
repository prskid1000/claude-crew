"""bossy.py: the coordinator + kit commands (bossy SKILL.md). python -X utf8 <kit>/kitlib/bossy/bossy.py <verb> [args]
A verb maps to 'bossy.lib.<module>:<function>'. Flags, stdout lines and exit codes match the former bossy entry.
Exit codes: 0 ok · 1 problem / not answered / blocked / REFUSED <verb> · 2 usage · 3 not run, nothing
changed: board beat unknown session (join first), land take QUEUED, land board on a stopped train (boarded, waits), land wait on a branch never
boarded, supervise -Collect skipped, deploy restart host busy · 4 wake wait / land wait: no event within -MaxMinutes (land wait: 1 BOUNCED).
"""
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if __name__ == 'bossy':   # imported by name, this folder first on sys.path: also the package (bossy.lib loads); the caller's sys.path kept
    __path__ = [_HERE]
    sys.path.append(os.path.dirname(_HERE))
else:
    sys.path[0] = os.path.dirname(_HERE)   # kitlib/: _kit + bossy.lib, never this folder
from _kit import cli

VERBS = dict(decide='bossy.lib.decide:decide', learn='bossy.lib.learn:learn')
VERBS.update({'heartbeat': 'bossy.lib.os_timer:heartbeat', 'guard-sendmessage': 'bossy.lib.guard_sendmessage:guard_sendmessage'})
VERBS.update(deploy='bossy.lib.deploys:deploy')
VERBS.update(bugbrief='bossy.lib.bugbrief:bugbrief', debate='bossy.lib.bugbrief:debate', plan='bossy.lib.testplan:plan')
VERBS.update(program='bossy.lib.program:program', param='bossy.lib.program:param', track='bossy.lib.track:track', report='bossy.lib.report:report',
            audit='bossy.lib.report:audit', cleanup='bossy.lib.cleanup:cleanup')
VERBS.update({'setup': 'bossy.lib.setup_check:setup', 'backup-local': 'bossy.lib.setup_check:backup_local', 'restore-local': 'bossy.lib.setup_check:restore_local'})
VERBS.update(board='bossy.lib.board:board', release='bossy.lib.board:release', wake='bossy.lib.wake:wake')
VERBS.update({'stop-wait': 'bossy.lib.wake:stop_wait'})
VERBS.update(land='bossy.lib.land_train:land', prepush='bossy.lib.kit_admin:prepush', precommit='bossy.lib.kit_admin:precommit',
            health='bossy.lib.kit_admin:health')
VERBS.update(launch='bossy.lib.launch:launch', budget='bossy.lib.launch:budget', recover='bossy.lib.recover:recover',
            pause='bossy.lib.recover:pause', resume='bossy.lib.recover:resume')
VERBS.update(supervise='bossy.lib.supervise:supervise', status='bossy.lib.supervise:status', stats='bossy.lib.usage:stats',
             storage='bossy.lib.storage:storage', usage='bossy.lib.usage_context:usage', shells='bossy.lib.supervise_stats:shells',
             learny='bossy.lib.learny:run_learny', tidy='bossy.lib.learny:run_learny', upkeep='bossy.lib.learny:upkeep', orphan='bossy.lib.orphans:orphan')   # the dashboard server: kitbag.py serve; tidy: learny's old name (owner dec-new-name)

if __name__ == '__main__':
    sys.exit(cli.dispatch('bossy.py', VERBS, sys.argv[1:], __doc__))
