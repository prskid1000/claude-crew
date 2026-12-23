"""envy.py: ONE shared local instance per env (kit.local.json localEnv.envs) that agents deploy branches to, test and debug
on; a service = a start command in a folder (default crafty.py stack `run`). Model: envy SKILL.md "Local testing".
  python -X utf8 <kit>/kitlib/envy/envy.py <verb> [args]
Verbs: envs · status · doctor [-Fix] · deploy · wait (-Id | -Until up [-Services] [-Timeout s]) · use -Services <svc,..> (+ deps) | -All · release · promote · task · logs [-Grep <re>] [-Since <min>] · events ·
       migrations · sql -Query (read-only) [-Fix: one guarded write on a lane DB, coordinator / kitty / datay] · dbtemp [-Kill <id>] (temp per db connection; storage.db.use / kill) · mark [-Name <n>] (marks = list) ·
       seed [-Check] · drop -Agent <id> [-Note <why>] | -Stale [-DryRun] (bossy.py release / supervise: layers of a finished agent,
       merged, gone or orphan ones)
       (owner) up -Services [-Owner] · unhold · restart -Services · down -Env <e> | -All · drop -Branch <b> · refresh · teardown · restore -Mark <n> | -Release <n>
       [-Schemas a,b] [-DryRun] [-UseToolRollback] · tenant list | drop -Name <t,..> [-DryRun] | orphans [-DryRun] | import -From <source> -Tenant <schema>
       [-As <name>] -Mask <profile> [-DryRun] [-Refresh] (lib/tenant_models.py) · cleanup [-Quick] [-DryRun] ·
       lanes -Migrate [-LanesOnly] [-DryRun] | -Sync [-DryRun] (lib/wt_pool.py lanes) ·
       priority high | normal -Run <run> | -Agent <id,..> (no op: the list; lib/shared_builds.py) · <verb> an adapter registers (kind envy-verb) ·
       _daemon -Env <env> [-Train <id> | -Start <svc> | -Aot <svc>] (controller, workers) · _exec (service wrapper)
Lanes (envs.<env>.lanes.max > 1): -Env <env> = the agent's lane, else (use / task) that lane, else (deploy) the least busy warm one; a cold one past localEnv.lanes.openAfterMinutes of queue wait, with room;
  -Lane <k> pins one; -Env <env><k> names one (both, for different lanes: refused); a deploy onto a lane another agent leases: a free lane with room, if any.
In: kit.local.json localEnv (envs inherit localEnv.defaults, then envs.<env>.extends; lanes), .state/localenv/<env>.env (secrets).
Out: text; status -Json, envs -Json.
Exit codes: 0 ok · 1 refused / rejected / rolled back / failed / services not up / seed not green or its DB down / db presets missing · 2 usage
  (unknown env, no localEnv) · 3 still running (wait -Id; use / task got no lease within -Wait).
DB parts (kitlib/crafty/parity.json): db.engine = lib/db_engines.py (kind db-engine); marks, slices, restore, the cascade guard
  (db.cascadeGuard) = lib/db_presets.py; tenants.model = lib/tenant_models.py + lib/tenant_schema.py (kind tenant-model);
  db.migrations.tool / migrations.tool = crafty/lib/<tool>.py (kind migration); db.rollback = any tool command, or the tool's
  name for its tag / rollback (only with db.restoreVia tool-then-kit or restore -UseToolRollback).
Sections: L42-57 base
"""
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if __name__ == 'envy':   # imported by name, this folder first on sys.path: also the package (envy.lib loads); the caller's sys.path kept
    __path__ = [_HERE]
    sys.path.append(os.path.dirname(_HERE))
else:
    sys.path[0] = os.path.dirname(_HERE)   # kitlib/: _kit + envy.lib, never this folder
from _kit import cli

VERBS = {v: 'envy.lib.verbs:verb_' + v.strip('_') for v in ('envs', 'status', 'doctor', 'deploy', 'wait', 'use', 'release', 'promote', 'task', 'logs', 'events',   # ref-ok: verb_ is a prefix
                                                             'migrations', 'sql', 'dbtemp', 'mark', 'marks', 'seed', 'drop', 'up', 'unhold', 'restart', 'down',
                                                             'refresh', 'teardown', 'restore', 'tenant', 'cleanup', 'lanes', 'priority', '_exec')}
VERBS['_daemon'] = 'envy.lib.daemon:run_daemon'


# ---- base: shared helpers of this module
def main(argv):
    """Dispatch an envy CLI verb or adapter-registered verb (empty argv prints header usage, exit 2)."""
    if argv and argv[0] == 'localenv':   # agents repeat the old action word: envy.py localenv mark
        argv = argv[1:]
    if not argv:   # the old script prints its first 14 header lines
        print('\n'.join(__doc__.strip('\n').splitlines()[:14]))
        return 2
    if argv[0].lower() not in VERBS and argv[0].lower() not in ('--help', '-h', '-?', '-help', 'help'):   # a verb an adapter registers
        from envy.lib import verbs
        VERBS.update(verbs.adapter_verbs())
    return cli.dispatch('envy.py', VERBS, argv, __doc__)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
