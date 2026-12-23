"""Budget: a tool + model's token budget, its handoff and run-stop fractions, board spend rows, model tiers and the models.override
(moved from usage.py; usage re-exports the names). Hook: supervise_flags_model_override.
Usage: from bossy.lib import budget; budget.budget(tool, model, window, role) · model_override() · tiers(). Exit codes: none (library).
Sections: L15-226 budget
"""
import contextlib, os, re
import os.path as osp

from _kit import config, jsonio, os_, params
from bossy.lib import util
from bossy.lib.util import parse_at
from bossy.lib.usage import _f, _i, _l, _num, _register_shown, board_run_topic, run_shown_row, run_title


# ---- budget: a tool + model's token budget, its handoff and run-stop fractions
def board_spend(e):
    """Format board spend ratio as `'<spend>k/<cap>k'` or `'—'`."""
    if e.get('spend') is None:
        return '—'
    cap = e['handoff'] if _f(e.get('handoff')) > 0 else e.get('budget')
    return f"{int(_f(e['spend']) / 1000)}k/{int(_f(cap) / 1000)}k"


def update_board_spend(active, board):
    """Refresh live board spend incrementally when token count changes by 5k+."""
    for e in (e for e in active if e and e.get('session')):
        tf1 = str(e.get('transcript') or '') or str((jsonio.read_json(osp.join(board, f"{e['session']}.json")) or {}).get('transcript') or '')
        sp1 = None
        if tf1:
            with contextlib.suppress(Exception):
                sp1 = os_.spend(tf1)
        if not sp1 or (e.get('spend') is not None and abs(_f(sp1.get('spend')) - _f(e['spend'])) < 5000):
            continue
        e['spend'] = sp1.get('spend')
        with contextlib.suppress(Exception):
            util.update_entry(osp.join(board, f"{e['session']}.json"), lambda x: dict(x, spend=sp1.get('spend')))


def show_board_rows(act, brief=False):
    """board show / join lines per run (returns the lines); brief (a crew join): one line per run, each agent with its items and a
    state other than working (padded rows with beat and spend were ~35 tokens per peer, ctxcut-5)."""
    if not act:
        return ['board: no other active agents']
    out = ['board (active agents):']
    g = {}
    for a in act:
        g.setdefault(str(a.get('run') or ''), []).append(a)
    _register_shown([run_shown_row(n, board_run_topic(x)) for n, x in g.items() if n] +
                    [['agent', str(a.get('agent')), re.sub('(?i)^area-', '', str(a.get('area') or '').strip()), str(a.get('type') or '').lower()] for a in act])
    from bossy.lib.supervise_stats import agent_label as label
    for name in sorted(g):
        rt = run_title(name, board_run_topic(g[name])) if name else ''
        if brief:
            its = lambda a: [x for x in re.split(r'[,\s]+', str(a.get('items') or '')) if x]   # whole ids: a cut one looks real
            who = [' '.join(x for x in (str(a.get('agent')), ','.join(its(a)[:2]) + (f' +{len(its(a)) - 2}' if len(its(a)) > 2 else ''),
                                        '' if a.get('status') == 'working' else str(a.get('status') or '')) if x)
                   for a in sorted(g[name], key=lambda a: str(a.get('agent')))]
            out.append(f"  run {rt or '(no run)'}{f' ({name})' if rt != name and name else ''}: {' · '.join(who)}"
                       f"{f' (rows: board show -Run {name})' if name else ''}")
            continue
        if name:
            out.append(f"  run {rt}{f' ({name})' if rt != name else ''}")
        for a in sorted(g[name], key=lambda a: str(a.get('agent'))):
            task = str(a.get('items') or '')
            cl = ','.join(osp.basename(str(w)) for w in _l(a.get('worktrees')) if w)
            al = label({'n': a.get('agent'), 'ar': a.get('area'), 'sub': a.get('type')})
            if re.sub(' · .*$', '', al) != str(a.get('agent')):
                al = f"{al} ({a.get('agent')})"
            hp = f"s{a['holderPid']}" if a.get('holderPid') else ''
            out.append(f"    {' '.join(x for x in (al, hp, task[:30], cl[:22], str(a.get('status'))) if x)} | beat {util.hhmm(a.get('beat'))}{f' | spend {board_spend(a)}' if a.get('budget') else ''}")
    return out


def instr_cap(window):
    """Compute instruction token start, cap, and watch thresholds for a budget window."""
    ei = (config.example().get('budget') or {}).get('instructions') or {}
    s = lambda k: _f(config.setting(f'budget.instructions.{k}', ei.get(k)))
    cap, pc = s('cap'), s('capPct')
    if window > 0 and pc > 0:
        cap = min(cap, pc * window)
    st = s('start')
    cap = max(cap, st + s('skillAlways'))
    return {'start': int(st), 'cap': int(cap), 'watch': int(max(st, cap * s('watchAt')))}


def local_base():
    """True when this session's API base URL is a local model proxy (models.local.baseUrl's host:port, plus budget.localBaseUrls:
    other proxies), whatever ANTHROPIC_MODEL says."""
    u = str(os.environ.get('ANTHROPIC_BASE_URL') or '').lower()
    ex = (config.example().get('budget') or {}).get('localBaseUrls')
    own = re.sub(r'^\w+://|/.*$', '', str(config.setting('models.local.baseUrl', '') or '').lower())
    return bool(u) and any(str(p).lower() in u for p in [own] + _l(config.setting('budget.localBaseUrls', ex)) if p)


def model_tool(model=''):
    """Identify the active agent tool host (`local`, `claude`, `KIT_TOOL`, `claude (CLAUDECODE)`, or `unknown`)."""
    if re.match(r'^local/', model or '') or os.environ.get('KIT_TOOL') == 'local' or local_base():
        return 'local'
    if re.match(r'(?i)^(claude|fable|opus|sonnet|haiku)', model or ''):
        return 'claude'
    return os.environ.get('KIT_TOOL') or ('claude' if os.environ.get('CLAUDECODE') else 'unknown')


def model_override():
    """Return the active `{model, until}` override if `now < until`, else None."""
    m = str(config.setting('models.override.model', '') or '').strip()
    u = config.setting('models.override.until', '')
    if not m or not u or not re.match(r'^\d{4}-\d\d-\d\d', str(u)):
        return None
    end = parse_at(u)
    n = parse_at(params.now())
    return {'model': m, 'until': end} if end and n < end else None


def _until(ov):
    s = ov['until'].astimezone().strftime('%Y-%m-%d %H:%M %z')
    return s[:-2] + ':' + s[-2:]


def tiers(tool_=''):
    """Resolve model tier mappings (`models.tiers.<tool>`) with fallback and active override precedence."""
    tool_ = tool_ or model_tool()
    ex = (((config.example().get('models') or {}).get('tiers') or {}).get(tool_)) or {}
    lo = config.setting(f'models.tiers.{tool_}', None)
    ov = model_override() if tool_ == 'claude' else None
    t, up = {}, ''
    for k in ('strong', 'balanced', 'fast'):
        v = str((lo.get(k) if isinstance(lo, dict) and k in lo else ex.get(k)) or '')
        if v:
            up = v
        t[k] = ov['model'] if ov else up
    t['inherit'] = ''
    return t


def model_note():
    ov = model_override()
    return f"MODEL {ov['model']} until {_until(ov)}: pass model: '{ov['model']}' to every agent you spawn (models.override)" if ov else None


def model_arg():
    ov = model_override()
    return f", model: '{ov['model']}'" if ov else None


def resolve_plan_model(model, tool_=''):
    ov = model_override() if model and model != 'inherit' and (tool_ or model_tool()) == 'claude' else None
    return ov['model'] if ov else model


def supervise_flags_model_override(auto_fix: bool = False):
    """Supervise hook: emit one INFO flag while a model override is active."""
    ov = model_override()
    if not ov:
        return []
    m = ov['model']
    return [{'level': 'INFO', 'what': f'model override {m} until {_until(ov)}', 'kind': 'MODEL OVERRIDE',
             'action': (f"Pass model: '{m}' on every Agent spawn and in learny args.model; buildy / testy args: bossy.py launch -Check -ArgsFile <args file> [-Script testy.js] writes it, as the LAST key: "
                        f"config: {{ tiers: {{ fast: '{m}', balanced: '{m}', strong: '{m}' }} }} (their first step runs before the CONFIG line; the rest and resumes take it from that line); "
                        'models.tiers stays as it is: after until it applies again (kit.local.json models.override)')}]


def budget(tool='', model='', window=0, role=''):
    """Compute token budget, handoff, instruction cap, and source details for an agent run."""
    ex = config.example().get('budget') or {}

    def row(n):
        o = config.setting(f'budget.defaults.{n}', None)
        return o if o else ((ex.get('defaults') or {}).get(n) or {})

    tool_ = 'local' if local_base() else (tool or model_tool(model))   # the proxy serves every call of this session
    n, tok, src, mis = 'unknown', 0, '', ''
    env = os.environ.get
    if tool_ == 'claude':
        model = model or str(env('ANTHROPIC_MODEL') or '')
        cm = [x for x in _l(config.setting('budget.models', [])) if isinstance(x, dict) and not str(x.get('row')).startswith('local')] or _l(ex.get('models'))
        m = model.lower()
        mr = next((x for x in cm if x.get('match') and re.search(x['match'], m)), None)
        big = bool(mr) and mr.get('row') == 'claude-1m'
        if mr or re.search('claude|opus|sonnet|haiku', m):
            if env('CLAUDE_CODE_DISABLE_1M_CONTEXT') == '1':
                big = False
            n = 'claude-1m' if big else 'claude-200k'
            tok = _i(row(n).get('tokens'))
            if env('CLAUDE_CODE_AUTO_COMPACT_WINDOW'):
                tok, src = _i(env('CLAUDE_CODE_AUTO_COMPACT_WINDOW')), 'env CLAUDE_CODE_AUTO_COMPACT_WINDOW'
            if env('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE'):
                tok, src = min(tok, int((1e6 if big else 2e5) * _f(env('CLAUDE_AUTOCOMPACT_PCT_OVERRIDE')) / 100)), 'env CLAUDE_AUTOCOMPACT_PCT_OVERRIDE'
    elif tool_ == 'local':
        n = 'local'
        lm = re.sub('^local/', '', model).lower() or str(env('ANTHROPIC_MODEL') or '').lower()
        lr = next((x for x in _l(config.setting('budget.models', [])) + _l(ex.get('models')) if isinstance(x, dict) and str(x.get('row')).startswith('local') and x.get('match') and re.search(x['match'], lm) and row(str(x['row']))), None) if lm else None
        if lr:
            n = str(lr['row'])
        elif local_base() and row('local-moe'):
            n = 'local-moe'   # a claude-named model behind the proxy: the served MoE's row
        tok = _i(row(n).get('tokens'))
        if window:
            tok, src = window, 'window given'
        elif _i(env('KIT_LOCAL_CTX')) > 0:
            if lr and tok != _i(env('KIT_LOCAL_CTX')):
                mis = f"CONTEXT MISMATCH: {lm} serves {_i(env('KIT_LOCAL_CTX'))} tokens, budget.defaults.{n}.tokens says {tok} -> set it to the served context (handoff follows the served one)"
            tok, src = _i(env('KIT_LOCAL_CTX')), 'served context (KIT_LOCAL_CTX)'
        elif lr:
            pass
        elif env('LLAMA_ARG_CTX_SIZE'):
            tok, src = _i(env('LLAMA_ARG_CTX_SIZE')), 'llama n_ctx (LLAMA_ARG_CTX_SIZE)'
        elif env('OLLAMA_CONTEXT_LENGTH'):
            tok, src = _i(env('OLLAMA_CONTEXT_LENGTH')), 'ollama OLLAMA_CONTEXT_LENGTH'
    if not tok:
        n, tok = 'unknown', _i(row('unknown').get('tokens'))
    if not src:
        src = row(n).get('source') or ''
    win = _i(config.setting('budget.window', ex.get('window')))
    if win <= 0:
        win = _i(ex.get('window'))
    dw = int(min(win, tok))
    h = _f(config.setting('budget.handoffAt', ex.get('handoffAt')))
    ho, by = int(tok * h), f'{n} {_num(h)} x ({src})'
    rv = config.setting(f'budget.agentCap.{role}', (ex.get('agentCap') or {}).get(role)) if role else None
    kc = _i(rv) if rv is not None else _i(config.setting('budget.agentCap.default', (ex.get('agentCap') or {}).get('default')))
    if 0 < kc < ho:
        ho, by = kc, f"kit budget {role if rv is not None else 'default'}"
    ic = instr_cap(dw)
    return {'tool': tool_, 'model': model, 'row': n, 'budget': tok, 'handoff': ho, 'capBy': by, 'handoffAt': h, 'design': dw, 'instrCap': ic['cap'], 'instrWatch': ic['watch'],
            'runStopAt': _f(config.setting('budget.runStopAt', ex.get('runStopAt'))), 'source': src, 'mismatch': mis}
