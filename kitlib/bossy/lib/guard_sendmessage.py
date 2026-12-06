"""guard_sendmessage: the PreToolUse SendMessage hook (bossy.py guard-sendmessage; lib/guard_sendmessage.py): crew -> crew messages
go through board msg; a send to a workflow agent is denied (it would resume a second copy on the same worktree).
Usage: bossy.py guard-sendmessage (hook JSON on stdin). Exit codes: 0 (allow, or a deny printed as hook JSON)."""
import json, os.path as osp, re, sys

from _kit import adapters, cli, jsonio


def _deny(why):
    print(why, file=sys.stderr)
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': why}},
                     separators=(',', ':')))
    return 0


@cli.quiet
def guard_sendmessage():
    """PreToolUse guard blocking coordinator/agent SendMessage calls when prohibited."""
    try:
        inp = json.loads(sys.stdin.read() or '{}') if not sys.stdin.isatty() else {}   # by hand: no stdin wait
    except ValueError:
        inp = {}
    to = str((inp.get('tool_input') or {}).get('to') or '').strip()
    # crew -> crew goes through the board so supervise and the dashboard see it; agent_id is set only inside a subagent
    if str(inp.get('agent_id') or '').strip():
        return _deny(f"Blocked: crew agents never SendMessage ('{to}'). Use: bossy.py board msg -Agent <you> -To <agent> -Kind <kind> -Text '<message>' "
                     '(supervise and the dashboard see every board message); only the coordinator (main session) may SendMessage.')
    m = re.fullmatch(r'a[0-9a-f]{12,}', to)
    if not m:
        return 0
    try:
        meta = adapters.invoke('transcript', 'claude', 'agent-meta', {'id': to})   # SendMessage: a Claude Code tool
    except Exception:   # noqa: BLE001 (a hook never fails the call)
        meta = None
    if not meta:
        return 0
    meta = str(meta)
    label = (jsonio.read_json(meta) or {}).get('description', '')
    return _deny(f"Blocked: '{to}' ({label}) is an agent inside workflow {osp.basename(osp.dirname(meta))}. SendMessage would resume a SECOND copy "
                 "of it that writes the same worktree. Relay through the wave's <brief>.contracts.md (agents re-read it before every push) and, "
                 "if needed, let the running agent's report come back to you.")
