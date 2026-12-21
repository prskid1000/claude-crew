"""localbench.py: replay recorded real agent steps against a local model and score them (crafty.py local bench).
  build  [-Set s] [-Roles r1,r2] [-N 4] [-Since yyyy-mm-dd] [-Transcripts dir] [-Force | -Add]   replay set from recorded steps, per
         role; an existing set: -Force empties it (results of a changed task are never reused: meta.promptSha), -Add tops each
         run unit up to -N with transcripts the set lacks (a unit with none: "no history")
         -Degrade <set> -Set <new> [-N 3]: a bad-prompt set: per role -N tasks of <set> with their prompt degraded mechanically (modes
         vague: steps cut to 400 chars · noformat: no schema block, no JSON-only line · noisy: numbered steps dropped, log noise added);
         cloud.json / schema.json kept; the answer shape reaches the model only through the run's system contract
         -Curate 200 [-Keep pilot,opus,gaps]: a fixed set from the whole history: every run unit that can go local, 3+ tasks
         where history has them, the rest by how often the unit ran; easy / typical / hard by tool calls; -Keep sets' tasks first
         (same prompt: old scores stay comparable); meta: unit, kind (script | analysis | step), scoring, why; frozen when built
         frozen set (<set>/set.json "frozen": true): build -Force / -Add / -Degrade into it refused; -Force -Unfreeze rebuilds it
  baseline -Model m [-Set s] [-Force]   the model's results copied to <model>_<MMDD> (diff's default -Against)
  Compare on the frozen set (-Set default: models.local.bench.set, else standard-200); don't rebuild it.
  coverage [-Set s,s2] [-Min 3] [-Json]   bench tasks per models.runOn unit and set; a unit under -Min: gap
  runon  [-Write <kit.local.json | kit.example.json>] [-Json]   every run unit (kitbag.py runon_units), its setting and source;
         -Write: missing units added as cloud, models.local.use folded in (its units local) and dropped, unknown units listed
  run    -Model m [-Set s] [-Ids a,b] [-Roles ..] [-TimeoutSec 540] [-Force] [-Shape replay|production] [-Cloud <tier>]   resumable: skips
         ids done (rc 0) on the same prompt + contract + schemaSent + shape (-Ids reruns); replay: --tools= + schema.json (-SchemaFile);
         ~contract: + the answer's shape as system text. production (<model>~production): a step's request: crew tools (refused by the
         deny-tool hook), the transcript's StructuredOutput schema (stepschema.json; none: deep shape, schemaSrc derived), models.local.env
         only; only its evidence moves a unit to local. -Cloud <tier> (cloud-<tier>): the cloud on the same task: the scorer's agreement
  merge  -Model m [-Set s]   shard rows (<model>_s<n>, newest at) + runs/ into <model>, then score
  score  -Model m [-Set s] [-Judge <model>]   strict / repairable / lenient JSON, schema, outcome per id; infra: rc 1-3, a server
         failure; failed: client exit 11-13, token limit, a step's rc 0 over 540 s; prodAccepted: the production parser; judge: free text
         by a cheap claude (models.local.bench.judge; none: word recall), cached in <set>/<model>/judge.json
  report -Model m [-Set s] [-Json] [-ByTier]   accept / prod rate, infra apart, p50 / p90 s, mode; -ByTier: per recorded tier, units within
         models.local.bench.withinPoints of the cloud rerun's rate (none: 100); -WriteRunonEvidence stores it (shape, qualifies)
  diff   -Model m [-Against m2] [-Set s] [-Json]   per role delta and the ids that flip; no -Against: the model's last baseline
A role: <agentType>:<step label> (workflow steps) or <agentType> (ad hoc). A task: the step's prompt, its tool calls with output (cut),
the answer's schema (cloud.json shape). Store: <state>/local-bench/<set>/tasks/<id>/, <set>/<model>/ (runs/, results.json, score.json).
Exit codes: 0 ok · 1 nothing to do / missing set · 2 usage · deny-tool: 2 refused.
Sections: L56-164 store · L167-304 runon · L307-341 reply parsing · L344-510 outcome · L513-669 build · L672-743 contract ·
  L746-964 curate · L967-1443 run
"""
import argparse, datetime, hashlib, json, os, re, shutil, signal, statistics, subprocess, sys, time
import os.path as osp
sys.path.insert(0, osp.join(osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__)))), 'bossy'))   # <kit>/skills/bossy
from kitbag import kit_path, local_config, local_config_path, runon_units, runon_unit_of, KIT_DIR  # noqa: E402
from _kit.jsonio import schema_errors  # noqa: E402  (kitbag put kitlib on the path)

CUT_RES, CUT_CMD, CUT_ALL = 2500, 1500, 60000
DEFAULT_ROLES = ['steppy', 'checky:close', 'checky:hold', 'kitty:learn', 'kitty:track', 'devy:track', 'devy:followups', 'checky:audit',
                 'checky:verify', 'checky:test', 'devy:build', 'devy:fix', 'watchy', 'vidy', 'revy', 'briefy', 'rechy', 'opsy', 'checky@lead', 'kitty@']
PREFIX = ('SHADOW TASK. No tools exist in this session: never call a tool, never search for one; every command below has already run.\n'
          'Below: the instructions a workflow step gave an agent, then every tool call that agent made, in order, with its output '
          '(long outputs cut). Your job: write the final answer that step returns, judged from those outputs, as ONE JSON object '
          'matching the schema at the end. Reply with the JSON object only: no prose, no code fence.\n\n=== STEP INSTRUCTIONS (already carried out) ===\n')
# run with the task's schema.json sent (-SchemaFile: the request's StructuredOutput tool): the one tool the prompt's "no tools" leaves
SO_NOTE = ("\nException to 'no tools' in the task: StructuredOutput exists. Call it exactly once, with the JSON answer as its input; "
           'call no other tool.\n')
# -Shape production: the crew's tools are listed (as in a workflow step) but refused (deny-tool)
PROD_NOTE = ("\nException to 'no tools' in the task: tools are listed, but every command already ran, so any call is refused. "
             'Call StructuredOutput exactly once, with the JSON answer as its input.\n')


# ---- store: models.local config, <state>/local-bench paths, JSON files
def lm():
    """crafty's local_model (server_failed, token_limit, the exe, STEP_SEC): one place for what production does."""
    kl = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))   # <kit>/kitlib
    if kl not in sys.path:
        sys.path.insert(0, kl)
    from crafty.lib import local_model
    return local_model


def cfg():
    return ((local_config(KIT_DIR, 'kit.local.json').get('models') or {}).get('local') or {})


def default_set():
    return str((cfg().get('bench') or {}).get('set') or 'standard-200')


def frozen(st):
    return bool((rjson(osp.join(bench_dir(st), 'set.json'), {}) or {}).get('frozen'))


def refused(a, st):
    """Why build must not write into set st (None: it may): tasks without -Force, a frozen set without -Force -Unfreeze."""
    td = osp.join(bench_dir(st), 'tasks')
    if frozen(st) and not (a.force and a.unfreeze):
        return f'build: set {st} is frozen (compare on it; don\'t rebuild): -Force -Unfreeze rebuilds it, or name a new -Set'
    if osp.isdir(td) and os.listdir(td) and not a.force and not (a.add and not a.degrade and not a.curate):
        return f'build: set {st} has tasks ({td}): -Force rebuilds it, -Add tops it up, or name a new -Set'
    return None


def bench_dir(st, model=None, create=False):
    """Return local-bench directory path for task set st (and optional model subdir)."""
    p = osp.join(kit_path('local-bench', create=create), re.sub(r'[^\w.-]', '_', st))
    if model:
        p = osp.join(p, re.sub(r'[^\w.-]', '_', model))
    if create:
        os.makedirs(p, exist_ok=True)
    return p


def done_rows(st, model):
    """results.json dicts that may hold this model's finished ids: its own; a shard (<model>[~contract]~s<n>) also its sibling shards'
    and the merged model's (a baseline <model>_<MMDD> or another model never; the merged model scores only its own rows)."""
    base, root = model.split('~')[0], bench_dir(st)
    dirs = {bench_dir(st, model)}
    if re.search(r'~s\d+$', model):
        shard = re.compile(re.escape(re.sub(r'[^\w.-]', '_', base)) + r'(_[a-z]+)*_s\d+')   # any mode's shards: ok() keeps only this mode's rows
        dirs |= {bench_dir(st, base)} | ({osp.join(root, d) for d in os.listdir(root) if shard.fullmatch(d)} if osp.isdir(root) else set())
    return [r for r in (rjson(osp.join(d, 'results.json'), {}) or {} for d in sorted(dirs)) if isinstance(r, dict)]


def rjson(p, default=None):
    """Read UTF-8 JSON file p, returning default on OSError or parse failure."""
    try:
        with open(p, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


def wjson(p, v):
    """Atomically write value v as pretty-printed UTF-8 JSON to path p."""
    os.makedirs(osp.dirname(p), exist_ok=True)
    tmp = f'{p}.{os.getpid()}.tmp'   # two writers never share one temp file
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(v, fh, ensure_ascii=False, indent=1)
    for i in range(40):   # Windows: a reader (a sibling shard) holding p open makes replace fail for a moment
        try:
            return os.replace(tmp, p)
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.05)


def locked_update(p, key, row, mine):
    """Set p[key] = row under a lock file (another writer's rows stay); mine: the rows this run saved, kept when a read fails."""
    lk = p + '.lock'
    for _ in range(1200):   # ~60 s, then the holder counts as dead
        try:
            fd = os.open(lk, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - osp.getmtime(lk) > 60:   # a writer that died holding it: renamed away first, so a lock taken meanwhile is never removed
                    gone = f'{lk}.{os.getpid()}.stale'
                    os.rename(lk, gone)
                    if time.time() - osp.getmtime(gone) > 60:
                        os.remove(gone)
                    else:   # a fresh lock moved by mistake: put back
                        os.rename(gone, lk)
            except OSError:
                pass
            time.sleep(0.05)
    else:
        raise TimeoutError(f'{lk}: held over 60 s; the row is not written (rerun the id)')
    try:
        res = {**mine, **(rjson(p, {}) or {}), key: row}   # the file's rows win; a failed read never writes a smaller file
        wjson(p, res)
        return res
    finally:
        os.close(fd)
        os.remove(lk)


# ---- runon: models.runOn units, edited in place in a config file (its layout kept: only the runOn object is rewritten)
def bench_unit(meta, units):
    """The run unit of a bench task (its role and step label); None: no unit (an ad hoc kind the manifest lacks)."""
    if meta.get('unit') in units:   # a curated task names its unit
        return meta['unit']
    role, label = str(meta.get('role') or ''), str(meta.get('label') or '')
    t = re.split(r'[:@]', role)[0]
    if '@' in role:
        return role if role in units else None
    if ':' in role or t == 'steppy':
        lab = label if t == 'steppy' else role.split(':', 1)[1]
        for u in (runon_unit_of(t, lab, units), runon_unit_of('steppy', lab, units)):   # a step whose steppy was unknown ran as another type
            if u in units:
                return u
        return None
    return t if t in units else None


def members(text, start):
    """{key: (key start, value start, value end)} of the JSON object whose { is at text[start] (its own keys only)."""
    dec, gap, i, out = json.JSONDecoder(strict=False), re.compile(r'[\s,]*'), start + 1, {}
    while True:
        i = gap.match(text, i).end()
        if text[i] == '}':
            return out
        k, j = dec.raw_decode(text, i)
        vs = re.compile(r'\s*:\s*').match(text, j).end()
        _, ve = dec.raw_decode(text, vs)
        out[k], i = (i, vs, ve), ve


def runon_text(ro, ind, nl):
    """Format models.runOn dictionary cleanly with compact JSON entries."""
    parts, line, out = [f'{json.dumps(u)}: {json.dumps(v, ensure_ascii=False, separators=(", ", ": "))}' for u, v in ro.items()], '', []
    for p in parts:
        if line and len(line) + len(p) > 150:
            out.append(line.rstrip(', '))
            line = ''
        line += p + ', '
    out.append(line.rstrip(', '))
    return '"runOn": {' + nl + (',' + nl).join(ind + x for x in out) + ' }'


def write_runon(path, ro, drop_use=False):
    """Replace (or add) models.runOn in a config file; drop_use: remove models.local.use. The rest of the file is untouched."""
    with open(path, 'rb') as fh:
        bom = fh.read(3) == b'\xef\xbb\xbf'
    with open(path, encoding='utf-8-sig', newline='') as fh:
        text = fh.read()
    nl = '\r\n' if '\r\n' in text else '\n'   # the file's own line ends and BOM are kept
    top = lambda: members(text, text.index('{'))
    if 'models' not in top():
        text = text[:text.rindex('}')].rstrip() + f',{nl} "models": {{}} }}{nl}'
    mo = top()['models'][1]
    if drop_use:
        lm = members(text, mo).get('local')
        us = lm and members(text, lm[1]).get('use')
        if us:
            after = re.compile(r'\s*,\s*').match(text, us[2])
            text = text[:us[0]] + text[after.end():] if after else re.sub(r',\s*$', '', text[:us[0]]) + text[us[2]:]
    mm = members(text, mo)
    ks = top()['models'][0]
    new = runon_text(ro, ' ' * (len(text[:ks]) - len(text[:ks].rstrip(' ')) + 2), nl)
    if 'runOn' in mm:
        text = text[:mm['runOn'][0]] + new + text[mm['runOn'][2]:]
    elif 'mode' in mm:   # next to the override that wins over it
        text = text[:mm['mode'][2]] + ', ' + new + text[mm['mode'][2]:]
    else:
        text = text[:mo + 1] + ' ' + new + (',' if mm else ' ') + text[mo + 1:]
    json.loads(text)   # never leave a broken config
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='') as fh:
        fh.write(('\ufeff' if bom else '') + text)
    os.replace(tmp, path)


def cmd_runon(a):
    """Recommend models.runOn unit assignments from local-bench scores."""
    units = runon_units()
    src = a.write or local_config_path(KIT_DIR, 'kit.local.json')
    conf = rjson(src, {}) if src else {}
    mo = conf.get('models') or {}
    have, use = mo.get('runOn') or {}, ((mo.get('local') or {}).get('use')) or []
    unknown = [u for u in have if u not in units]
    if a.write:
        ro = {u: have.get(u, 'cloud') for u in units}
        for w in use:   # the retired list: '<type>' = all its units, '<type>:<label prefix>' = its steps
            for u in units:
                if not units[u]['boot'] and (u == w or u.startswith(w + ':') or u.startswith(w + '@') or (':' in w and u.startswith(w))):
                    ro[u] = {**ro[u], 'on': 'local'} if isinstance(ro[u], dict) else 'local'
        ro.update({u: have[u] for u in unknown})   # never dropped silently: listed below, the owner removes them
        write_runon(a.write, ro, drop_use=bool(use))
        have = ro
    on = lambda v: (v.get('on') if isinstance(v, dict) else v) or 'cloud'
    rows = [{'unit': u, 'on': on(have.get(u, 'cloud')), 'set': u in have, 'by': units[u]['by'], 'boot': units[u]['boot']} for u in units]
    if a.json:
        print(json.dumps({'file': src, 'units': rows, 'unknown': unknown, 'use': use})); return 0
    nl = sum(r['on'] == 'local' for r in rows)
    print(f'{len(rows)} run units in {src or "(no kit.local.json)"}: {nl} local, {len(rows) - nl} cloud, {sum(not r["set"] for r in rows)} not set (cloud)'
          + (f'; models.local.use folded in: {", ".join(use)}' if a.write and use else ''))
    for r in rows:
        print(f'  {r["unit"]:28} {r["on"]:6} {r["by"]}{" (before CONFIG: always cloud)" if r["boot"] else ""}{"" if r["set"] else " · not set"}')
    for u in unknown:
        print(f'  UNKNOWN {u}: no such run unit (a typo or a retired step): remove it')
    if use and not a.write:
        print('  models.local.use is retired: crafty.py local bench runon -Write <kit.local.json> folds it into models.runOn')
    return 1 if unknown else 0


def set_names(a):
    root = kit_path('local-bench')
    return a.sets or (sorted(d for d in os.listdir(root) if osp.isdir(osp.join(root, d, 'tasks'))) if osp.isdir(root) else [])


def cmd_coverage(a):
    """Report benchmark task coverage across run units and curated sets."""
    units, sets = runon_units(), set_names(a)
    cnt, unmapped = {u: {s: 0 for s in sets} for u in units}, {}
    for s in sets:
        td = osp.join(bench_dir(s), 'tasks')
        for tid in sorted(os.listdir(td)) if osp.isdir(td) else []:
            m = rjson(osp.join(td, tid, 'meta.json'), {}) or {}
            u = bench_unit(m, units)
            if u:
                cnt[u][s] += 1
            else:
                unmapped[str(m.get('role'))] = unmapped.get(str(m.get('role')), 0) + 1
    rows = [{'unit': u, 'by': units[u]['by'], 'sets': cnt[u], 'total': sum(cnt[u].values()), 'gap': sum(cnt[u].values()) < a.min} for u in units]
    tot = sum(r['total'] for r in rows) + sum(unmapped.values())
    if a.json:
        print(json.dumps({'sets': sets, 'min': a.min, 'tasks': tot, 'units': rows, 'unmapped': unmapped})); return 0
    print(f'coverage: {sum(not r["gap"] for r in rows)}/{len(rows)} units with {a.min}+ tasks · {tot} tasks in {", ".join(sets) or "no set"}'
          + ''.join(f' · {s} {sum(r["sets"][s] for r in rows)}' for s in sets))
    for r in rows:
        print(f'  {r["unit"]:28} {r["total"]:3}  {" ".join(f"{s} {n}" for s, n in r["sets"].items())}{"  GAP" if r["gap"] else ""}')
    if unmapped:
        print('  no unit (an ad hoc kind the manifest lacks): ' + ', '.join(f'{k} {v}' for k, v in sorted(unmapped.items())))
    return 0


# ---- reply parsing: strict (the whole reply), repairable (fence / raw newlines), lenient (the longest object anywhere)
def json_object(t):
    """Extract the largest balanced JSON object substring from text t, or None."""
    dec, best, span = json.JSONDecoder(strict=False), None, -1
    for m in re.finditer(r'\{', t or ''):
        try:
            v, end = dec.raw_decode(t, m.start())
        except ValueError:
            continue
        if isinstance(v, dict) and v and end - m.start() > span:
            best, span = v, end - m.start()
    return best


def parse_reply(t):
    """Parse structured JSON reply from raw model output (handling code fences or embedded objects)."""
    t = (t or '').strip()
    tool_rx = r'<tool_call>|<function=|"tool_calls"|"name"\s*:\s*"(Bash|PowerShell|Read|Grep|Glob|Edit|Write|ToolSearch|shell)"'
    out = {'strict': None, 'repairable': None, 'lenient': None, 'toolText': bool(re.search(tool_rx, t))}
    try:
        out['strict'] = json.loads(t)
    except ValueError:
        pass
    body = re.sub(r'^```(?:json)?\s*|\s*```$', '', t)
    try:
        out['repairable'] = json.loads(body, strict=False)
    except ValueError:
        pass
    out['lenient'] = json_object(t)
    return out


def valid(v, s):
    """Validate decoded benchmark answer v against its schema: the validator a local workflow step's reply passes (_kit.jsonio)."""
    return not schema_errors(v, s)


# ---- outcome: the same decision as the cloud answer, by the answer's shape
def facts(text):
    """Extract deterministic factual tokens (URLs, counts, status words, IDs) from output text."""
    t = str(text)
    fs = set(re.findall(r'https?://\S+?(?=[\s)\]`\'",;]|$)', t)) | set(re.findall(r'\b\d+/\d+\b', t))
    lead = re.match(r'\s*([A-Z][A-Z_]{3,})\b', t)   # a step's status word (RECORDED, READY, OVERFLOW)
    return {f.rstrip('.') for f in fs | ({lead.group(1)} if lead else set())}


ITEM_KEYS = ('id', 'code', 'file', 'path', 'check', 'ref', 'name', 'title', 'key', 'task')


def salient(text):
    """Words that carry the facts: identifiers, paths, numbers, words of 5+ letters."""
    ws = (w.rstrip('.:!-') for w in re.findall(r'[\w./:#!-]+', str(text).lower()))
    return {w for w in ws if len(w) >= 5 or re.search(r'\d|[._/:#!]', w)}


def recall(c, l):
    """Share of the cloud text's facts in the local text; a local text 4x longer than needed is an echo, not an answer."""
    cs, ls = salient(c), salient(l)
    if not cs:
        return float(' '.join(str(c).lower().split()) == ' '.join(str(l).lower().split()))
    return 0.0 if len(ls) > 4 * max(4, len(cs)) else len(cs & ls) / len(cs)


def enum(s):
    """A status, id, path, URL or name (compared exactly): one word; prose is compared by its words, or judged."""
    return len(s) <= 300 and not re.search(r'\s', s.strip())


def item_key(x):
    return next((str(x[k]).strip().lower() for k in ITEM_KEYS if isinstance(x, dict) and x.get(k) not in (None, '')), None)


JUDGE = None   # set by score: (reference, candidate) -> bool | None (None: no verdict, word recall decides)


def text_same(c, l):
    """Compare cloud vs local step output text parity via extracted factual tokens."""
    if not str(l or '').strip():
        return False
    r = recall(c, l)
    if r >= 0.8 or JUDGE is None:
        return r >= 0.5
    v = JUDGE(str(c), str(l))
    return r >= 0.5 if v is None else v


def cloud_exe():
    """The claude client the way local runs resolve it (models.local.commands.claude)."""
    m = lm()
    return m.resolve_local_model_exe('claude', m.local_model_config()) or shutil.which('claude') or 'claude'


def cloud_env(extra):
    """A cloud call's env: a local session's proxy, token and mode never reach it (the judge, -Cloud)."""
    env = {k: v for k, v in os.environ.items() if k not in ('ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN', 'KIT_MODEL_MODE', 'KIT_TOOL', 'ANTHROPIC_MODEL',
                                                             'ANTHROPIC_SMALL_FAST_MODEL', 'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'KIT_LOCAL_CTX')}
    return {**env, **extra}


def make_judge(model, path):
    """One claude call per text pair (cached by content): the verdict and its reason are kept in judge.json for audit."""
    cache = rjson(path, {}) or {}
    exe = cloud_exe()
    env = cloud_env({'ANTHROPIC_CUSTOM_HEADERS': 'User-Agent: kit-local-bench-judge', 'KIT_AGENT': 'localbench-judge'})
    ask = ('Reference text:\n<<<\n%s\n>>>\n\nCandidate text:\n<<<\n%s\n>>>\n\nDoes the candidate state the same facts as the reference, with no '
           'contradiction and nothing invented? Wording, order and level of detail may differ; a missing minor detail is fine; a missing or '
           'wrong key fact (id, number, name, decision, state) is not. Reply with ONE JSON object only: {"same": true or false, "reason": "<one sentence>"}')

    def judge(c, l):
        key = sha(c + '\0' + l)
        if key in cache:
            return cache[key]['same']
        try:
            pr = subprocess.run([exe, '-p', '--model', model, '--tools=', '--strict-mcp-config', '--no-session-persistence'], input=ask % (c[:3000], l[:3000]),   # param-ok: hang bound
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180, env=env)
            d = json_object(pr.stdout)
        except (OSError, subprocess.SubprocessError):
            d = None
        if not isinstance(d, dict) or not isinstance(d.get('same'), bool):
            return None
        cache[key] = {'same': d['same'], 'reason': str(d.get('reason', ''))[:300], 'judge': model, 'ref': c[:240], 'cand': l[:240], **({'cut': True} if max(len(c), len(l)) > 3000 else {})}
        wjson(path, cache)
        return d['same']
    return judge


def same_value(c, l):
    """One field: flags, numbers and short strings equal; long text by its salient words; lists item by item; objects field by field."""
    if isinstance(c, bool):
        return l is c or str(l).lower() == str(c).lower()
    if isinstance(c, (int, float)):
        try:
            return not isinstance(l, bool) and float(l) == c
        except (TypeError, ValueError):
            return False
    if c is None:
        return l in (None, '', [], {})
    if isinstance(c, str):
        return c.strip().lower() == str(l if l is not None else '').strip().lower() if enum(c) else text_same(c, l)
    if isinstance(c, dict):
        return isinstance(l, dict) and compare(c, l)[0]
    if isinstance(c, list):
        return list_match(c, l if isinstance(l, list) else [])[0]
    return c == l


def list_match(c, l):
    """Each cloud item finds its local item (same id / file / name..., else most of its words) with the same short fields."""
    if not c:
        return not l, f'items: {len(l)} where none'
    vals = lambda x: ' '.join(map(str, x.values())) if isinstance(x, dict) else str(x)   # an item's words, not its key names
    used, hit = set(), 0
    for ci in c:
        k = item_key(ci)
        if isinstance(ci, dict):
            cands = [j for j, li in enumerate(l) if j not in used and isinstance(li, dict) and (item_key(li) == k if k is not None else recall(vals(ci), vals(li)) >= 0.5)]
            j = max(cands, key=lambda j: sum(same_value(v, l[j].get(f)) for f, v in ci.items()), default=None)   # the closest of equal keys
            ok = j is not None and compare(ci, l[j])[0]
        else:
            j = next((j for j, li in enumerate(l) if j not in used and same_value(ci, li)), None)
            ok = j is not None
        if j is not None and ok:
            used.add(j)
            hit += 1
    extra = len(l) - len(used)
    return hit / len(c) >= 0.6 and extra <= max(1, len(c) // 2), f'items {hit}/{len(c)}' + (f' +{extra} extra' if extra else '')


def compare(cloud, loc):
    """Every flag, count and status / id field the same (the decision), and >= 70% of the rest."""
    if not cloud:
        return not loc, 'fields 0/0'
    loc = loc if isinstance(loc, dict) else {}
    bad = [k for k, v in cloud.items() if not same_value(v, loc.get(k))]
    gate = [k for k in bad if isinstance(cloud[k], (bool, int, float)) or (isinstance(cloud[k], str) and enum(cloud[k]))]
    return not gate and (len(cloud) - len(bad)) / len(cloud) >= 0.7, f'fields {len(cloud) - len(bad)}/{len(cloud)}' + (f' differ {bad[:5]}' if bad else '')


def outcome(loc, cloud):
    """Evaluate local vs cloud task reply parity (structural JSON fields or output facts)."""
    if set(cloud) == {'ok', 'output'}:   # a step's {ok, output}: same ok, the output's URLs, counts and status word
        if loc.get('ok') != cloud.get('ok'):
            return False, f"ok {loc.get('ok')} vs {cloud.get('ok')}"
        cf = facts(cloud.get('output', ''))
        hit = {f for f in cf if f in str(loc.get('output', ''))}
        if not cf:
            return True, 'ok same; no URL, count or status word to compare'
        return len(hit) / len(cf) >= 0.8, f'facts {len(hit)}/{len(cf)}' + (f' missing {sorted(cf - hit)[:4]}' if cf - hit else '')
    if 'reclassify' in cloud and 'newDefects' in cloud:   # a note audit: the same defect / notExercised ids, the same new defect count
        ids = lambda o, k: sorted(str(x.get('id')) for x in o.get('reclassify') or [] if isinstance(x, dict) and x.get(k))
        same = ids(loc, 'defect') == ids(cloud, 'defect') and ids(loc, 'notExercised') == ids(cloud, 'notExercised') and len(loc.get('newDefects') or []) == len(cloud.get('newDefects') or [])
        return same, f"defect {ids(loc, 'defect')} vs {ids(cloud, 'defect')}; newDefects {len(loc.get('newDefects') or [])} vs {len(cloud.get('newDefects') or [])}"
    if set(cloud) == {'commit'}:   # a ship text (the commit, or an MR spec that renders it): same type, subject <= 72 chars, its facts
        if 'commit' in loc:
            subj, body = str(loc['commit']).strip().split('\n')[0], str(loc['commit'])
            ltype = re.split(r'[(:!]', subj)[0]
        else:
            subj = f"{loc.get('type')}({loc.get('scope')}): {loc.get('change')}"
            body = subj + ' ' + ' '.join(f"{c.get('text', '')} {c.get('technical', '')}" for c in loc.get('changes') or [] if isinstance(c, dict))
            ltype = loc.get('type')
        ctype = re.split(r'[(:!]', cloud['commit'].strip())[0]
        rc = recall(cloud['commit'], body)
        return ltype == ctype and len(subj) <= 72 and (rc >= 0.4 or (JUDGE is not None and text_same(cloud['commit'], body))), f"type {ltype} vs {ctype}; subject {len(subj)} ch; facts {round(rc * 100)}%"
    return compare(cloud, loc)   # any other answer: >= 70% of its fields the same (see same_value)


# ---- build: recorded subagent transcripts -> tasks
def transcript_root(arg):
    """Resolve Claude Code session transcript root directory from arg or defaults."""
    if arg:
        return arg
    ws = osp.dirname(KIT_DIR)   # the workspace: the kit is its .claude folder
    return osp.join(osp.expanduser('~'), '.claude', 'projects', re.sub(r'[^A-Za-z0-9]', '-', ws))


def read_transcript(path):
    """Parse Claude JSONL transcript into tool-call sequence, final output, model, and prompt."""
    pend, seq, final, model, prompt, last_text = {}, [], None, '', '', ''
    with open(path, encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            if not model:
                mm = re.search(r'exact model ID is (?:claude-)?([a-z]+)', ln)
                model = mm.group(1) if mm else ''
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            c = (e.get('message') or {}).get('content')
            if e.get('type') == 'user' and not prompt:
                prompt = c if isinstance(c, str) else ''.join(x.get('text', '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')
            for x in c if isinstance(c, list) else []:
                if x.get('type') == 'text' and e.get('type') == 'assistant' and x.get('text', '').strip():
                    last_text = x['text']
                elif x.get('type') == 'tool_use':
                    if x.get('name') == 'StructuredOutput':
                        final = x.get('input')
                    else:
                        pend[x['id']] = (x.get('name'), x.get('input'))
                elif x.get('type') == 'tool_result' and x.get('tool_use_id') in pend:
                    cc = x.get('content')
                    s = cc if isinstance(cc, str) else '\n'.join(str(y.get('text', '')) for y in cc if isinstance(y, dict)) if isinstance(cc, list) else str(cc)
                    nm, inp = pend.pop(x['tool_use_id'])
                    seq.append((nm, inp, s))
    if final is None:
        final = json_object(last_text)   # an ad hoc agent: its final report's JSON
    return prompt, seq, final, model


def cut(s, n):
    return s if len(s) <= n else s[:n // 2] + f'\n[... {len(s) - n} chars cut ...]\n' + s[-n // 2:]


def replay(seq):
    """Format parsed transcript tool-call sequence for offline benchmark replay."""
    parts = [f'[{i}] {nm}: {cut(str(inp.get("command") if isinstance(inp, dict) and "command" in inp else json.dumps(inp, ensure_ascii=False)), CUT_CMD)}\noutput:\n{cut(res, CUT_RES)}\n'
             for i, (nm, inp, res) in enumerate(seq, 1)]
    while len('\n'.join(parts)) > CUT_ALL and len(parts) > 3:   # keep the first call and the latest ones
        parts.pop(1)
    return '\n'.join(parts)


def role_of(meta, path):
    """Infer agent role/unit name from subagent metadata dict or transcript filename."""
    t = meta.get('agentType') or ''
    if os.sep + 'workflows' + os.sep in path or '/workflows/' in path.replace('\\', '/'):
        return f"{t}:{re.split(r'[:@ ]', meta.get('description') or '')[0]}"
    return t


def kind_of(prompt):
    """An ad hoc agent's kind from its brief: 'role lead', else 'Kind mr' / 'kind: plan'."""
    head = prompt[:1500]
    if re.search(r'\brole[: ]+lead\b', head, re.I):
        return 'lead'
    for m in re.finditer(r'(?im)(?:^|[.,;]\s*)kind[: ]+([a-z][\w-]*)\b(?!\s*/)', head):   # 'Kind mr.', 'role test, kind task'; not 'kind window / sweep'
        if m.group(1).lower() not in ('of', 'the', 'a', 'an', 'this', 'that'):
            return m.group(1).lower()
    return ''


def wanted(want, role):
    """A wanted role matches itself, a bare type all its steps and kinds (checky), type@ its ad hoc runs only, type@kind its kind."""
    if want.endswith('@'):
        return ':' not in role and role.split('@')[0] == want[:-1]
    return role == want or role.split(':')[0].split('@')[0] == want or role.startswith(want + '@')


def cmd_build(a):
    """Build curated local-bench task fixtures from recorded transcripts."""
    root = transcript_root(a.transcripts)
    if refused(a, a.set):
        print(refused(a, a.set)); return 1
    if not osp.isdir(root):
        print(f'build: no transcripts at {root} (-Transcripts <dir>)'); return 1
    want = list(a.roles or ([u for u, e in runon_units().items() if not e['boot'] and ('@' in u or ':' in u)] if a.add else DEFAULT_ROLES))   # -Add: every run unit
    since = datetime.datetime.strptime(a.since, '%Y-%m-%d').timestamp() if a.since else time.time() - 14 * 86400
    sd, made, seen = bench_dir(a.set, create=True), {}, set()
    old = osp.join(sd, 'tasks')
    units, have, used = runon_units(), {}, set()   # -Add: tasks per unit already in the set; transcripts any set holds
    if a.add:
        for s in set_names(argparse.Namespace(sets=[])):
            sd2 = osp.join(bench_dir(s), 'tasks')
            for tid in os.listdir(sd2):
                om = rjson(osp.join(sd2, tid, 'meta.json'), {}) or {}
                used.add(om.get('transcript'))
                if s == a.set:
                    ou = bench_unit(om, units) or om.get('role')
                    have[ou] = have.get(ou, 0) + 1
    if not a.add and osp.isdir(old) and os.listdir(old):
        for e in os.listdir(sd):   # tasks and every model's runs and scores: ids are reused
            shutil.rmtree(osp.join(sd, e)) if osp.isdir(osp.join(sd, e)) else os.remove(osp.join(sd, e))
    metas = []
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith('.meta.json'):
                p = osp.join(dp, f)
                js = p[:-len('.meta.json')] + '.jsonl'
                if osp.exists(js) and osp.getmtime(js) >= since:
                    metas.append((osp.getmtime(js), p, js))
    for _, p, js in sorted(metas, reverse=True):   # newest first
        m = rjson(p, {})
        role = role_of(m, js)
        if not any(wanted(re.split(r'[@:]', w)[0], role) for w in want):   # a unit (steppy:release) by its type; matched below
            continue
        prompt, seq, final, model = read_transcript(js)
        if ':' not in role and kind_of(prompt):
            role = f'{role}@{kind_of(prompt)}'   # ad hoc: per kind (revy@mr, revy@plan, checky@lead)
        hit = role if any(wanted(w, role) or bench_unit({'role': role, 'label': m.get('description')}, units) == w for w in want) else None
        key = (bench_unit({'role': hit, 'label': m.get('description')}, units) or hit) if a.add and hit else hit   # -Add caps per unit
        if not hit or have.get(key, 0) + made.get(key, 0) >= a.n or js in used or not isinstance(final, dict) or not final or not seq or prompt[:3000] in seen:
            continue
        seen.add(prompt[:3000])
        made[key] = made.get(key, 0) + 1
        slug, nr = re.sub(r'[^a-z0-9]+', '-', hit.lower()).strip('-'), made[key]
        while a.add and osp.exists(osp.join(sd, 'tasks', f'{slug}-{nr}')):
            nr += 1
        tid = f'{slug}-{nr}'
        sch = deep_schema(final)
        body = PREFIX + prompt[:20000] + '\n\n=== TOOL CALLS ALREADY RUN (in order) ===\n' + replay(seq)
        body += f'\n\n=== JSON SCHEMA OF THE ANSWER (reply with the JSON object only) ===\n{json.dumps(sch)}\n'
        td = osp.join(sd, 'tasks', tid)
        os.makedirs(td, exist_ok=True)
        with open(osp.join(td, 'prompt.md'), 'w', encoding='utf-8') as fh:
            fh.write(body)
        wjson(osp.join(td, 'schema.json'), sch)
        wjson(osp.join(td, 'cloud.json'), final)
        wjson(osp.join(td, 'meta.json'), {'id': tid, 'role': hit, 'tier': model, 'label': m.get('description'), 'transcript': js, 'calls': len(seq), 'promptSha': sha(body)})
    missing = [w for w in want if not any(wanted(w, r) or r == w for r in made) and not (a.add and have.get(w, 0) >= a.n)]
    print(f"build {a.set}: {sum(made.values())} task(s) in {sd}: " + ', '.join(f'{k} {v}' for k, v in made.items()) + (f' · no history: {", ".join(missing)}' if missing else ''))
    return 0 if made or a.add else 1


def tasks_of(a):
    """Load filtered benchmark task definitions and IDs for set a.set."""
    td = osp.join(bench_dir(a.set), 'tasks')
    ids = sorted(os.listdir(td)) if osp.isdir(td) else []
    if a.ids:
        if set(a.ids) - set(ids):
            print(f'run: unknown ids {", ".join(sorted(set(a.ids) - set(ids)))} (not in set {a.set})', file=sys.stderr)
        ids = [i for i in ids if i in a.ids]
    if a.roles:
        ids = [i for i in ids if (rjson(osp.join(td, i, 'meta.json'), {}) or {}).get('role') in a.roles]
    return td, ids


# ---- contract: what a production agent already has as system text (AGENTS.md "Final answer", StructuredOutput's schema)
def deep_schema(v):
    """The answer's shape with the keys of list items and nested objects (the production schema names them; a type-only one hides them)."""
    names = {bool: 'boolean', int: 'number', float: 'number', str: 'string'}
    if isinstance(v, dict):
        return {'type': 'object', 'properties': {k: deep_schema(x) for k, x in v.items()}, 'required': list(v)}
    if isinstance(v, list):
        d = next((x for x in v if isinstance(x, dict)), None)
        return {'type': 'array', 'items': deep_schema(d)} if d else {'type': 'array'}
    return {'type': names[type(v)]} if type(v) in names else {}


def contract_of(td, tid):
    cloud = rjson(osp.join(td, tid, 'cloud.json'), {}) or {}
    return ('Your whole reply is ONE JSON object: no analysis, no reasoning, no prose before or after, no code fence. Shape of the answer '
            '(every key required, values copied from the tool outputs, list items with the keys shown):\n' + json.dumps(deep_schema(cloud), ensure_ascii=False) + '\n')


MODES = ('vague', 'noformat', 'noisy')
NOISE = ['2026-01-01T00:00:00Z INFO heartbeat ok', 'WARN retry 1/3 after timeout (ignored)', 'DEBUG cache hit ratio 0.93', 'INFO gc pause 12ms']
STEPS_AT, CALLS_AT, SCHEMA_AT = '=== STEP INSTRUCTIONS (already carried out) ===\n', '\n\n=== TOOL CALLS ALREADY RUN (in order) ===\n', '\n\n=== JSON SCHEMA OF THE ANSWER'


def degrade(body, mode):
    """A real task prompt made worse on purpose, mechanically: the same tool outputs; scoring keeps schema.json and cloud.json."""
    pre, rest = body.split(STEPS_AT, 1)
    steps, rest = rest.split(CALLS_AT, 1)
    calls, _, schema = rest.partition(SCHEMA_AT)
    pre = pre.replace('as ONE JSON object matching the schema at the end. Reply with the JSON object only: no prose, no code fence.', 'as JSON.')
    if mode == 'vague':
        steps = steps[:400]
    elif mode == 'noisy':
        steps = '\n'.join(ln for ln in steps.splitlines() if not re.match(r'\s*(\d+[.)]|[-*]) ', ln))
        calls = '\n'.join(NOISE) + '\n' + calls + '\n' + '\n'.join(reversed(NOISE))
    out = pre + STEPS_AT + steps + CALLS_AT + calls + '\n'
    return out if mode == 'noformat' else out + SCHEMA_AT + schema


def cmd_degrade(a):
    """Generate controlled degraded-input variants of an existing benchmark task set."""
    src, dst = osp.join(bench_dir(a.degrade), 'tasks'), osp.join(bench_dir(a.set, create=True), 'tasks')
    if not osp.isdir(src):
        print(f'build: no set {a.degrade} to degrade'); return 1
    if a.set == a.degrade:
        print('build: -Set must name a new set, not the source'); return 2
    if refused(a, a.set):
        print(refused(a, a.set)); return 1
    shutil.rmtree(dst, ignore_errors=True)
    per, made = {}, 0
    for tid in sorted(os.listdir(src)):
        m = rjson(osp.join(src, tid, 'meta.json'), {}) or {}
        role = m.get('role') or tid
        if (a.roles and role not in a.roles) or per.get(role, 0) >= min(a.n, 3):
            continue
        try:
            with open(osp.join(src, tid, 'prompt.md'), encoding='utf-8') as fh:
                text = fh.read()
            mode = MODES[per.get(role, 0) % 3]
            body = degrade(text, mode)
        except (OSError, ValueError):
            continue
        per[role] = per.get(role, 0) + 1
        nid = f'{tid}-{mode}'
        os.makedirs(osp.join(dst, nid), exist_ok=True)
        with open(osp.join(dst, nid, 'prompt.md'), 'w', encoding='utf-8') as fh:
            fh.write(body)
        for f in ('schema.json', 'cloud.json'):
            shutil.copy(osp.join(src, tid, f), osp.join(dst, nid, f))
        wjson(osp.join(dst, nid, 'meta.json'), dict(m, id=nid, degrade=mode, source=f'{a.degrade}/{tid}', promptSha=sha(body)))
        made += 1
    print(f"build {a.set}: {made} degraded task(s) from {a.degrade}: " + ', '.join(f'{k} {v}' for k, v in per.items()))
    return 0 if made else 1


# ---- curate: a fixed, stratified set from the whole history (build -Curate N); the set it writes is frozen
ANALYSIS = re.compile(r'triage|review|revy|rechy|briefy|decide|debate|spec|brief|plan|watchy|audit|verify|dispute|question|compare|learn|retro')


def first_prompt(js):
    """The transcript's brief (first user text) and its model id, read up to both only."""
    prompt, model = None, ''
    with open(js, encoding='utf-8', errors='replace') as fh:
        for i, ln in enumerate(fh):
            if i > 60 or (prompt is not None and model):
                break
            if not model:
                mm = re.search(r'"model":\s*"(claude-[a-z0-9-]+)"', ln)
                model = mm.group(1) if mm else ''
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get('type') == 'user' and prompt is None:
                c = (e.get('message') or {}).get('content')
                prompt = c if isinstance(c, str) else ''.join(x.get('text', '') for x in c or [] if isinstance(x, dict) and x.get('type') == 'text')
    return prompt or '', model


def tiers():
    """{model alias: tier} from models.tiers.claude (fast / balanced / strong -> haiku / sonnet / opus)."""
    conf = (local_config(KIT_DIR, 'kit.local.json').get('models') or {}).get('tiers') or {}
    tm = conf.get('claude') or {'fast': 'haiku', 'balanced': 'sonnet', 'strong': 'opus'}
    return {str(v).lower(): k for k, v in tm.items()}


def tier_of(model, tmap):
    """A model id or alias (claude-opus-5-5, opus) -> its tier; an unknown model: other."""
    m = str(model or '').lower()
    return next((t for al, t in tmap.items() if al and al in m), 'other')


def task_traits(unit, cloud):
    """kind: script (a STEP that returns command output) | analysis | step; scoring: how the answer is judged without a model
    where it can be (exact: ok + output facts · verdict: the flags / status words gate · keys: fields; judge: free text only)."""
    kind = 'script' if unit.startswith('steppy') else 'analysis' if ANALYSIS.search(unit) else 'step'
    if set(cloud) == {'ok', 'output'}:
        scoring = 'exact'
    elif any(isinstance(v, bool) or (isinstance(v, str) and enum(v)) for v in cloud.values()):
        scoring = 'verdict'
    elif any(isinstance(v, (int, float, list, dict)) for v in cloud.values()):
        scoring = 'keys'
    else:
        scoring = 'judge'
    return kind, scoring


def spread(items, k):
    """k items spread over a list sorted by difficulty (tool calls): easy, typical and hard ones."""
    if k >= len(items):
        return list(items)
    return [items[min(len(items) - 1, int((i + 0.5) * len(items) / k))] for i in range(k)]


def level(calls, cuts):
    return 'easy' if calls <= cuts[0] else 'hard' if calls >= cuts[1] else 'typical'


def quotas(n, strata):
    """{(unit, tier): tasks}: each unit up to 3 (its tiers in turn), each tier near its share (half real volume, half equal),
    the rest to the stratum with the most recorded runs per task it has."""
    q = {s: 0 for s in strata}
    nu = len({s[0] for s in strata})
    floor = 3 if n >= nu else 1   # owner: 3+ per unit wins over N (the set grows); N under the unit count: 1 each
    for u in sorted({s[0] for s in strata}):
        mine = sorted((s for s in strata if s[0] == u), key=lambda s: -strata[s]['runs'])
        for _ in range(floor):
            s = next((s for s in mine if q[s] < strata[s]['avail'] and q[s] == min(q[x] for x in mine if q[x] < strata[x]['avail'])), None)
            if s:
                q[s] += 1
    vol = {}
    for (u, t), e in strata.items():
        vol[t] = vol.get(t, 0) + e['runs']
    tot = sum(vol.values()) or 1
    share = {t: 0.5 * v / tot + 0.5 / len(vol) for t, v in vol.items()}
    target = {t: round(n * share[t]) for t in vol}
    left = n - sum(q.values())
    while left > 0:
        have = {t: sum(q[s] for s in q if s[1] == t) for t in vol}
        open_s = [s for s in strata if q[s] < strata[s]['avail']]
        under = [s for s in open_s if have[s[1]] < target[s[1]]] or open_s
        if not under:
            break
        s = max(under, key=lambda x: strata[x]['runs'] / (q[x] + 1))
        q[s] += 1
        left -= 1
    return q, target


def cmd_curate(a):
    """Curate top representative benchmark tasks per unit from raw transcripts."""
    root = transcript_root(a.transcripts)
    if refused(a, a.set):
        print(refused(a, a.set)); return 1
    if not osp.isdir(root):
        print(f'build: no transcripts at {root} (-Transcripts <dir>)'); return 1
    if a.set in [x for x in re.split(r'[,\s]+', a.keep) if x]:
        print(f'build: -Keep names the set being built ({a.set}): keep other sets, or copy it to a new -Set first'); return 2
    units = {u: e for u, e in runon_units().items() if not e['boot']}   # a boot unit always runs in the cloud
    tmap, cand = tiers(), []
    for dp, _, fs in os.walk(root):
        for f in fs:
            if not f.endswith('.meta.json'):
                continue
            js = osp.join(dp, f[:-len('.meta.json')] + '.jsonl')
            if not osp.exists(js):
                continue
            m = rjson(osp.join(dp, f), {}) or {}
            role = role_of(m, js)
            prompt, model = first_prompt(js)
            if ':' not in role and kind_of(prompt):
                role = f'{role}@{kind_of(prompt)}'
            u = bench_unit({'role': role, 'label': m.get('description')}, units)
            if u:
                cand.append({'js': js, 'unit': u, 'tier': tier_of(model, tmap), 'role': role, 'label': m.get('description'), 'size': osp.getsize(js)})
    keep = []   # tasks of the -Keep sets: their prompt as it was scored
    for s in [x for x in re.split(r'[,\s]+', a.keep) if x]:
        td = osp.join(bench_dir(s), 'tasks')
        for tid in sorted(os.listdir(td)) if osp.isdir(td) else []:
            m = rjson(osp.join(td, tid, 'meta.json'), {}) or {}
            u = bench_unit(m, units)
            if u and not m.get('degrade'):
                keep.append({'src': osp.join(td, tid), 'from': f'{s}/{tid}', 'unit': u, 'tier': tier_of(m.get('tier'), tmap), 'meta': m, 'js': m.get('transcript'), 'calls': int(m.get('calls') or 0)})
    kept_js = {k['js'] for k in keep}
    strata = {}
    for c in cand:
        e = strata.setdefault((c['unit'], c['tier']), {'runs': 0, 'avail': 0, 'cand': [], 'keep': []})
        e['runs'] += 1
        if c['js'] not in kept_js:
            e['avail'] += 1
            e['cand'].append(c)
    for k in keep:
        e = strata.setdefault((k['unit'], k['tier']), {'runs': 0, 'avail': 0, 'cand': [], 'keep': []})
        e['avail'] += 1
        e['keep'].append(k)
    q, target = quotas(a.curate, strata)
    sd = bench_dir(a.set, create=True)
    for e in os.listdir(sd):
        shutil.rmtree(osp.join(sd, e)) if osp.isdir(osp.join(sd, e)) else os.remove(osp.join(sd, e))
    made, per_tier, seen, slugs = {}, {}, set(), {}

    def tid_of(u):
        made[u] = made.get(u, 0) + 1
        slug = re.sub(r'[^a-z0-9]+', '-', u.lower()).strip('-')
        slugs[slug] = slugs.get(slug, 0) + 1   # devy@fix and devy:fix share a slug
        return f'{slug}-{slugs[slug]}'

    for (u, t), e in sorted(strata.items()):
        why = f"unit {u}, tier {t}: {e['runs']} recorded runs, {q[(u, t)]} task(s) here"
        kp = sorted(e['keep'], key=lambda k: k['calls'])
        cs = sorted(k['calls'] for k in kp) or [0]
        cuts = (cs[len(cs) // 3], cs[2 * len(cs) // 3])
        took = 0
        pick = spread(kp, q[(u, t)])
        for k in pick + [k for k in kp if k not in pick]:   # a transcript two kept sets share: the next one
            if took >= q[(u, t)]:
                break
            if k['js'] in seen:
                continue
            seen.add(k['js'])
            tid = tid_of(u)
            shutil.copytree(k['src'], osp.join(sd, 'tasks', tid))
            kind, scoring = task_traits(u, rjson(osp.join(k['src'], 'cloud.json'), {}) or {})
            wjson(osp.join(sd, 'tasks', tid, 'meta.json'), dict(k['meta'], id=tid, unit=u, cloudTier=t, kind=kind, scoring=scoring, level=level(k['calls'], cuts),
                                                                source=k['from'], why=f"{why}; kept from {k['from']} (old scores comparable)"))
            took += 1
        need, picked = q[(u, t)] - took, []
        pool = sorted((c for c in e['cand'] if c['js'] not in seen), key=lambda c: c['size'])   # file size: a cheap proxy for tool calls
        first = spread(pool, min(len(pool), need * 3))   # easy / typical / hard first; the rest when some have no final answer
        for c in first + [c for c in pool if c not in first][:40]:   # bounded: a unit whose runs end without JSON
            if len(picked) >= need:
                break
            prompt, seq, final, model = read_transcript(c['js'])
            if not isinstance(final, dict) or not final or not seq or prompt[:3000] in seen:
                continue
            seen.update((c['js'], prompt[:3000]))
            picked.append((c, prompt, seq, final, model))
        cs = sorted(len(p[2]) for p in picked) or [0]
        cuts = (cs[len(cs) // 3], cs[2 * len(cs) // 3])
        for c, prompt, seq, final, model in picked:
            tid = tid_of(u)
            sch = deep_schema(final)
            body = PREFIX + prompt[:20000] + '\n\n=== TOOL CALLS ALREADY RUN (in order) ===\n' + replay(seq)
            body += f'\n\n=== JSON SCHEMA OF THE ANSWER (reply with the JSON object only) ===\n{json.dumps(sch)}\n'
            td = osp.join(sd, 'tasks', tid)
            os.makedirs(td, exist_ok=True)
            with open(osp.join(td, 'prompt.md'), 'w', encoding='utf-8') as fh:
                fh.write(body)
            wjson(osp.join(td, 'schema.json'), sch)
            wjson(osp.join(td, 'cloud.json'), final)
            kind, scoring = task_traits(u, final)
            lv = level(len(seq), cuts)
            wjson(osp.join(td, 'meta.json'), {'id': tid, 'unit': u, 'role': c['role'], 'tier': model, 'cloudTier': t, 'label': c['label'], 'transcript': c['js'],
                                               'calls': len(seq), 'kind': kind, 'scoring': scoring, 'level': lv, 'promptSha': sha(body),
                                               'why': f'{why}; {lv} by tool calls ({len(seq)})'})
            took += 1
        per_tier[t] = per_tier.get(t, 0) + took
    byu = {}   # level by rank of tool calls within the unit (a stratum of 1-3 tasks has no terciles)
    for tid in os.listdir(osp.join(sd, 'tasks')):
        mp = osp.join(sd, 'tasks', tid, 'meta.json')
        byu.setdefault((rjson(mp, {}) or {}).get('unit'), []).append(mp)
    for mps in byu.values():
        ms = sorted(((rjson(mp, {}) or {}) | {'_p': mp} for mp in mps), key=lambda m: int(m.get('calls') or 0))
        for i, m in enumerate(ms):
            mp = m.pop('_p')
            m['level'] = 'easy' if 3 * i < len(ms) else 'hard' if 3 * i >= 2 * len(ms) else 'typical'
            wjson(mp, m)
    n = sum(made.values())
    gaps = [f'{u} {made.get(u, 0)}' for u in units if made.get(u, 0) < 3]
    wjson(osp.join(sd, 'set.json'), {'frozen': True, 'built': datetime.datetime.now().isoformat(timespec='seconds'), 'target': a.curate, 'tasks': n, 'keep': a.keep,
                                     'tiers': per_tier, 'tierTarget': target, 'units': made})
    print(f'build {a.set}: {n} task(s) over {len(made)} unit(s), frozen ({sd}); per tier: '
          + ', '.join(f'{t} {v} (target {target.get(t)})' for t, v in sorted(per_tier.items())) + f'; under 3 (history has fewer): {", ".join(gaps) or "none"}')
    return 0 if n else 1


# ---- run: each task through crafty.py local claude (the launcher's checks, seat and env), no tools, one id at a time
def cmd_run(a):
    """Execute curated benchmark tasks against local model backend and save raw replies."""
    td, ids = tasks_of(a)
    if not ids:
        print(f'run: no tasks in set {a.set} (local bench build first)'); return 1
    prod, cloud_tier = getattr(a, 'shape', 'replay') == 'production', getattr(a, 'cloud', '')
    if prod and cloud_tier:
        print('run: -Cloud runs the replay shape (the scorer\'s agreement rate); drop -Shape production'); return 2
    if prod and 'production' not in a.model.split('~'):   # stored apart from the replay rows: <model>~production[~s<n>]
        a.model = re.sub(r'^([^~]+)', r'\1~production', a.model)
    if cloud_tier:
        a.model = f'cloud-{cloud_tier}'
    shape = 'production' if prod else 'replay'
    md = bench_dir(a.set, a.model, create=True)
    res_p = osp.join(md, 'results.json')
    res = rjson(res_p, {}) or {}
    env = dict(os.environ)
    real, bare = a.model.split('~')[0], prod or 'contract' not in a.model.split('~')   # a shard (<m>~contract~s1) too
    benv = (cfg().get('bench') or {}).get('env') if not prod else None   # production: models.local.env only, as a step sends
    for k, v in (benv if isinstance(benv, dict) else {} if prod else {'ANTHROPIC_CUSTOM_HEADERS': 'User-Agent: kit-local-bench'}).items():   # every User-Agent names the kit (local_model_env)
        if v is None:
            env.pop(k, None)
        else:
            env[k] = str(v)
    if prod:
        env.pop('ANTHROPIC_CUSTOM_HEADERS', None)
    crafty = osp.join(KIT_DIR, 'kitlib', 'crafty', 'crafty.py')
    deny = osp.join(md, 'deny-tools.json')   # production: every tool call but StructuredOutput is refused by a PreToolUse hook
    if prod:
        hook = f'"{sys.executable}" -X utf8 "{osp.abspath(__file__)}" deny-tool'.replace('\\', '/')
        wjson(deny, {'hooks': {'PreToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': hook}]}]},   # a crashed hook: the deny list still refuses
                     'permissions': {'deny': ['Read', 'Grep', 'Glob', 'Bash', 'PowerShell', 'Write', 'Edit', 'WebFetch', 'WebSearch']}})
    for tid in ids:
        meta = rjson(osp.join(td, tid, 'meta.json'), {}) or {}
        psha = meta.get('promptSha')
        con = '' if bare else contract_of(td, tid)
        csha = sha(con)
        sf, src = (step_schema(td, tid, meta) if prod else (osp.join(td, tid, 'schema.json'), 'derived'))   # the schema as a request field (StructuredOutput's input_schema)
        sch = rjson(sf, None)
        sent = isinstance(sch, dict) and bool(sch)
        ok = lambda r: ((r or {}).get('rc') == '0' and r.get('promptSha') == psha and r.get('contract') == csha and bool(r.get('schemaSent')) == sent
                        and (r.get('shape') or 'replay') == shape)   # rows before shape existed: replay
        if not a.force and any(ok(r.get(tid)) for r in done_rows(a.set, a.model)):
            continue   # ran on this prompt (this shard, a sibling shard or the merged model, read now: a resumed or parallel run); a refusal or a timeout runs again
        # --tools= (not --tools ''): a .cmd shim drops an empty argument
        os.makedirs(osp.join(md, 'runs'), exist_ok=True)
        cp = osp.join(md, 'runs', tid + '.system.md')
        sys_txt = con + ((PROD_NOTE if prod else SO_NOTE) if sent else '')
        if sys_txt:
            with open(cp, 'w', encoding='utf-8') as fh:
                fh.write(sys_txt)
        flags = ['--strict-mcp-config', '--no-session-persistence'] + (['--append-system-prompt-file', cp] if sys_txt else [])
        if cloud_tier:   # the cloud client itself: no launcher, seat or proxy
            argv = [cloud_exe(), '-p', '--output-format', 'json', '--model', cloud_tier, '--tools='] + (['--json-schema', json.dumps(sch)] if sent else []) + flags
            env = cloud_env({'ANTHROPIC_CUSTOM_HEADERS': 'User-Agent: kit-local-bench-cloud'})
        else:
            agent_type = re.split(r'[:@]', str(meta.get('role') or ''))[0] if prod else ''
            rest = ['--'] + (['--permission-mode', 'dontAsk', '--settings', deny] if prod else ['--tools=']) + flags
            argv = ([sys.executable, '-X', 'utf8', crafty, 'local', 'claude', '-Model', real, '-Agent', a.agent, '-WaitMinutes', '0', '-PromptFile', osp.join(td, tid, 'prompt.md')]
                    + (['-SchemaFile', sf] if sent else []) + (['-AgentType', agent_type] if agent_type else []) + ['-DeadlineSec', str(a.timeoutsec)] + rest)
        t0 = time.time()
        from _kit.proc import spawn_hidden
        pin = None
        if cloud_tier:
            with open(osp.join(td, tid, 'prompt.md'), 'rb') as fh:
                pin = fh.read()
        sin = {'stdin': subprocess.PIPE} if pin is not None else {}
        cwd = osp.join(md, 'runs') if prod else osp.join(td, tid)   # production: never next to cloud.json (the reference answer)
        pr = (subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **sin) if os.name == 'nt'   # shares the console: Ctrl+C reaches it
              else spawn_hidden(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **sin))
        try:
            out, err = pr.communicate(pin, timeout=a.timeoutsec) if pin is not None else pr.communicate(timeout=a.timeoutsec)
            rc = pr.returncode
        except subprocess.TimeoutExpired:
            if os.name == 'nt':   # the client is a grandchild: end the whole tree
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(pr.pid)], capture_output=True)
            else:
                os.killpg(pr.pid, signal.SIGKILL)
            try:
                out, err = pr.communicate(timeout=10)   # param-ok: hang bound
            except subprocess.TimeoutExpired:
                out, err = b'', b''
            rc = 'timeout'
        os.makedirs(osp.join(md, 'runs'), exist_ok=True)
        with open(osp.join(md, 'runs', tid + '.json'), 'wb') as fh:
            fh.write(out or b'')
        with open(osp.join(md, 'runs', tid + '.err'), 'wb') as fh:
            fh.write(err or b'')
        if rc not in (0, 'timeout') and not cloud_tier:
            mark_down_if_server(out, err)
        rc = 10 + rc if cloud_tier and rc in (1, 2, 3) else rc   # the client's own 1-3, as the launcher reports them
        row = {'id': tid, 'rc': str(rc), 'sec': round(time.time() - t0, 1), 'at': datetime.datetime.now().isoformat(timespec='seconds'), 'client': 'claude', 'promptSha': psha, 'contract': csha, 'schemaSent': sent,
               **({'shape': shape, 'schemaSrc': src} if prod else {})}   # replay rows keep the old keys (rows without shape read as replay)
        res = locked_update(res_p, tid, row, res)   # another writer's rows stay (shards resumed while the old one ran, 12-21: ~70 tasks redone)
        print(f"run {tid}: rc {rc}, {res[tid]['sec']} s", flush=True)
    return 0


def step_schema(td, tid, meta):
    """-Shape production: (schema file, source) of the step's own schema: the StructuredOutput tool's input_schema in the task's
    transcript, read once into stepschema.json; none there (an ad hoc agent's final report): the answer's deep shape (deepschema.json)."""
    sp, dp = osp.join(td, tid, 'stepschema.json'), osp.join(td, tid, 'deepschema.json')
    if osp.exists(sp):
        return sp, 'transcript'
    found = None

    def walk(o):
        nonlocal found
        if isinstance(o, dict):
            if o.get('name') == 'StructuredOutput' and isinstance(o.get('input_schema'), dict):
                found = o['input_schema']
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    tp = str(meta.get('transcript') or '')
    if osp.isfile(tp):
        with open(tp, encoding='utf-8', errors='replace') as fh:
            for ln in fh:
                if '"StructuredOutput"' in ln and 'input_schema' in ln:
                    try:
                        walk(json.loads(ln))
                    except ValueError:
                        pass
    if found:
        wjson(sp, found)
        return sp, 'transcript'
    if not osp.exists(dp):
        wjson(dp, deep_schema(rjson(osp.join(td, tid, 'cloud.json'), {}) or {}))
    return dp, 'derived'


def cmd_deny_tool(a):
    """PreToolUse hook of a production-shape run: StructuredOutput passes; any other tool is refused (exit 2: the reason goes to the model)."""
    try:
        name = str((json.loads(sys.stdin.read() or '{}') or {}).get('tool_name') or '')
    except ValueError:
        name = ''
    if name == 'StructuredOutput':
        return 0
    print(f'{name or "this tool"} does not run in this replay: every command already ran (its output is in the task). Answer with StructuredOutput.', file=sys.stderr)
    return 2


def cmd_merge(a):
    """The shards' rows (<model>[~mode]~s<n>, the newest at per id) and their runs/ files into <model>, then score it."""
    root, base = bench_dir(a.set), re.sub(r'[^\w.-]', '_', a.model)
    shards = sorted(d for d in (os.listdir(root) if osp.isdir(root) else []) if re.fullmatch(re.escape(base) + r'_s\d+', d))
    if not shards:
        print(f'merge: no shards {base}_s<n> in {root}'); return 1
    md = bench_dir(a.set, a.model, create=True)
    res_p, got = osp.join(md, 'results.json'), 0
    for d in shards:
        for tid, r in (rjson(osp.join(root, d, 'results.json'), {}) or {}).items():
            have = (rjson(res_p, {}) or {}).get(tid)
            if not isinstance(r, dict) or (have and str(have.get('at') or '') >= str(r.get('at') or '')):
                continue
            for ext in ('.json', '.err', '.system.md'):
                src = osp.join(root, d, 'runs', tid + ext)
                if osp.exists(src):
                    os.makedirs(osp.join(md, 'runs'), exist_ok=True)
                    shutil.copyfile(src, osp.join(md, 'runs', tid + ext))
            locked_update(res_p, tid, r, {})
            got += 1
    print(f'merge {a.set}/{a.model}: {got} row(s) from {len(shards)} shard(s) ({", ".join(shards)})')
    return cmd_score(a)


def mark_down_if_server(out, err):
    """A shard's failed run caused by the server marks the shared probe down, as a workflow step's does (crafty local run)."""
    try:
        m = lm()
        o, e = (out or b'').decode('utf-8', 'replace'), (err or b'').decode('utf-8', 'replace')
        if m.server_failed(o, e):
            m.mark_down(m.local_model_config(), (e.strip().splitlines() or o.strip().splitlines() or [''])[-1])
    except Exception as x:
        print(f'run: probe mark-down skipped ({x})', file=sys.stderr)


def reply_of(path):
    """Read raw text reply saved from a model benchmark run."""
    raw = open(path, encoding='utf-8', errors='replace').read().strip() if osp.exists(path) else ''
    for ln in reversed(raw.splitlines()):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get('structured_output') is not None:   # a run with the schema sent: the StructuredOutput call
            return json.dumps(d['structured_output'], ensure_ascii=False)
        if isinstance(d, dict) and 'result' in d:
            return str(d.get('result') or '')
    return raw   # no JSON result line: the whole stdout


def cmd_score(a):
    """Score saved local model replies against cloud baselines (and optional judge)."""
    global JUDGE
    td, ids = tasks_of(a)
    md = bench_dir(a.set, a.model)
    jm = a.judge or str((cfg().get('bench') or {}).get('judge') or '')
    judge = make_judge(jm, osp.join(md, 'judge.json')) if jm and jm != 'off' else None
    res = rjson(osp.join(md, 'results.json'), {}) or {}
    sc_p = osp.join(md, 'score.json')
    sc = {k: v for k, v in (rjson(sc_p, {}) or {}).items() if osp.isdir(osp.join(td, k))}   # ids of a rebuilt set drop out
    m, bare = lm(), 'contract' not in a.model.split('~')
    for tid in ids:
        r = res.get(tid)
        meta = rjson(osp.join(td, tid, 'meta.json'), {}) or {}
        shape = (r or {}).get('shape') or 'replay'
        sch = rjson(step_schema(td, tid, meta)[0] if shape == 'production' else osp.join(td, tid, 'schema.json'), None)
        if (not r or r.get('promptSha') != meta.get('promptSha') or bool(r.get('schemaSent')) != (isinstance(sch, dict) and bool(sch))
                or (r.get('contract') is not None and r.get('contract') != sha('' if bare or shape == 'production' else contract_of(td, tid)))):
            sc.pop(tid, None)   # never run, run on an older prompt, or in the other mode (schema sent or prompt only, contract or bare: never one rate)
            continue
        schema, cloud = sch or {}, rjson(osp.join(td, tid, 'cloud.json'), {})
        JUDGE = judge if meta.get('scoring') in (None, 'judge') else None   # a curated task with objective fields: no model call
        raw = open(osp.join(md, 'runs', tid + '.json'), encoding='utf-8', errors='replace').read() if osp.exists(osp.join(md, 'runs', tid + '.json')) else ''
        err = open(osp.join(md, 'runs', tid + '.err'), encoding='utf-8', errors='replace').read() if osp.exists(osp.join(md, 'runs', tid + '.err')) else ''
        rp = parse_reply(reply_of(osp.join(md, 'runs', tid + '.json')))
        best = next((rp[k] for k in ('strict', 'repairable', 'lenient') if isinstance(rp[k], dict)), None)
        sv = best is not None and valid(best, schema)
        oc, why = outcome(best, cloud) if sv else (False, 'tool-call-text' if rp['toolText'] else 'no schema-valid JSON')
        res_l = m.result_line(raw)
        pv = m.reply_value(res_l)   # what a workflow step takes: StructuredOutput, else the result text as JSON (fence stripped)
        prod_ok = isinstance(pv, dict) and valid(pv, schema) and bool(outcome(pv, cloud)[0])
        client = r['rc'] not in ('0', 'timeout', '1', '2', '3')
        if r['rc'] in ('1', '2', '3') or (client and m.server_failed(raw, err)):
            oc, why = None, f"infra: rc {r['rc']} ({'launcher refusal' if not client else 'server failure'}; {err[-160:].strip()})"   # never the model's
        elif client:   # the client's own exit (11-13: API error, token limit, context): production falls back on it, so it fails here
            oc, prod_ok = False, False
            why = f"{'token limit' if m.token_limit(res_l, raw + err) else 'client error'}: rc {r['rc']} ({str((res_l or {}).get('subtype') or '')} {str((res_l or {}).get('result') or err)[-160:].strip()})"
        if r['rc'] == '0' and ':' in str(meta.get('role') or '') and float(r.get('sec') or 0) > m.STEP_SEC:
            oc, prod_ok, why = False, False, f"over the step deadline ({r['sec']} s > {m.STEP_SEC} s: production ends it)"
        sc[tid] = {'id': tid, 'role': meta.get('role'), 'tier': meta.get('tier'), 'cloudTier': meta.get('cloudTier') or tier_of(meta.get('tier'), tiers()), 'rc': r['rc'], 'sec': r['sec'], 'strict': isinstance(rp['strict'], dict),
                   'repairable': isinstance(rp['repairable'], dict), 'lenient': isinstance(rp['lenient'], dict), 'toolText': rp['toolText'],
                   'schema': sv, 'outcome': oc, 'accepted': bool(isinstance(rp['strict'], dict) and sv and oc), 'prodAccepted': prod_ok, 'clientErr': client and oc is not None,
                   'why': why, 'schemaSent': bool(r.get('schemaSent')), 'shape': shape}
    JUDGE = None
    wjson(sc_p, sc)
    print(f'score {a.set}/{a.model}: {len(sc)} scored, {sum(s["accepted"] for s in sc.values())} accepted ({sc_p})')
    return 0


def is_infra(s):
    """No evidence either way: a launcher refusal or a server failure (score's outcome None); rows scored before: rc 1-3."""
    return s['rc'] not in ('0', 'timeout') and (s.get('outcome') is None if 'clientErr' in s else s['rc'] in ('1', '2', '3'))


def summary(sc):
    """Aggregate benchmark score metrics grouped by role/unit."""
    roles = {}
    for s in sc.values():
        roles.setdefault(s['role'], []).append(s)
    rows = []
    for role, ss in sorted(roles.items()):
        secs = sorted(s['sec'] for s in ss if s['rc'] == '0')
        infra = sum(is_infra(s) for s in ss)
        rated = len(ss) - infra   # the rate counts every id but launcher refusals and server failures (a client error or token limit fails)
        rows.append({'role': role, 'tier': '/'.join(sorted({s.get('tier') or '?' for s in ss})), 'n': len(ss), 'accepted': sum(s['accepted'] for s in ss),
                     'rate': round(100 * sum(s['accepted'] for s in ss) / rated) if rated else None, 'infra': infra,
                     'prodRate': round(100 * sum(bool(s.get('prodAccepted')) for s in ss) / rated) if rated and any('prodAccepted' in s for s in ss) else None, 'clientErr': sum(bool(s.get('clientErr')) for s in ss),
                     'badJson': sum(not s['strict'] for s in ss if s['rc'] == '0'),
                     'repairable': sum(s['repairable'] and not s['strict'] for s in ss if s['rc'] == '0'), 'toolText': sum(s['toolText'] for s in ss),
                     'timeouts': sum(s['rc'] == 'timeout' for s in ss), 'p50': round(statistics.median(secs), 1) if secs else None,
                     'p90': secs[min(len(secs) - 1, round(0.9 * (len(secs) - 1)))] if secs else None})
    return rows


def pct(rate):
    return '-' if rate is None else f'{rate}%'


def write_evidence(a, sc):
    """models.runOn.<unit>.evidence.<set> = this model's accepted / answered tasks of that unit; the unit's cloud | local stays."""
    p, units = local_config_path(KIT_DIR, 'kit.local.json'), runon_units()
    if not p:
        print('report: no kit.local.json: evidence not written'); return
    td = osp.join(bench_dir(a.set), 'tasks')
    per = {}
    for tid, s in sc.items():
        u = bench_unit(rjson(osp.join(td, tid, 'meta.json'), {}) or {'role': s.get('role')}, units)
        if u and not is_infra(s):   # infra fails are no evidence
            e = per.setdefault(u, [0, 0, set()])
            e[0] += bool(s['accepted'])
            e[1] += 1
            e[2].add(s.get('shape') or 'replay')
    ro = dict(((rjson(p, {}) or {}).get('models') or {}).get('runOn') or {})
    within, base = int((cfg().get('bench') or {}).get('withinPoints') or 15), cloud_rates(a.set)
    for u, (acc, n, shapes) in per.items():
        v = ro.get(u, 'cloud')
        v = dict(v) if isinstance(v, dict) else {'on': v}
        ref = base.get(u, 100)   # the cloud's own agreement on this unit (run -Cloud), else the recorded output = 100
        shape = 'production' if shapes == {'production'} else 'replay'   # only production-shape evidence can move a unit to local
        v['evidence'] = {**(v.get('evidence') or {}), (a.set if shape == 'replay' else f'{a.set}~production'): {'model': a.model, 'shape': shape, 'accepted': acc, 'n': n, 'rate': round(100 * acc / n), 'cloudRate': ref,
                                                               'at': datetime.date.today().isoformat(), 'qualifies': 100 * acc / n >= ref - within}}
        ro[u] = v
    write_runon(p, ro)
    print(f'report: evidence for {len(per)} unit(s) written to {p} (models.runOn.<unit>.evidence.{a.set}; settings unchanged; replay-shape evidence never moves a unit to local)')


def cloud_rates(st):
    """Per run unit: the accept rate of the cloud reruns (cloud-<tier>, run -Cloud) against the recorded output: the scorer's noise."""
    root, units, per = bench_dir(st), runon_units(), {}
    for d in (os.listdir(root) if osp.isdir(root) else []):
        if not d.startswith('cloud-'):
            continue
        for tid, s in (rjson(osp.join(root, d, 'score.json'), {}) or {}).items():
            u = bench_unit(rjson(osp.join(root, 'tasks', tid, 'meta.json'), {}) or {'role': s.get('role')}, units)
            if u and s['rc'] == '0' and d == f"cloud-{s.get('cloudTier')}":   # a cloud error says nothing on agreement; only the unit's own tier
                e = per.setdefault(u, [0, 0])
                e[0] += bool(s['accepted'])
                e[1] += 1
    return {u: round(100 * x / y) for u, (x, y) in per.items() if y}


def mode_of(sc):
    """A score's request mode: '<replay | production> shape, schema sent' (StructuredOutput tool) or 'prompt only' (rows before it), or 'mixed'."""
    ms = {(s.get('shape') or 'replay', bool(s.get('schemaSent'))) for s in sc.values()}
    return 'mixed' if len(ms) > 1 else 'prompt only' if not ms or ms == {('replay', False)} else f"{next(iter(ms))[0]} shape, {'schema sent' if next(iter(ms))[1] else 'prompt only'}"


def cmd_report(a):
    """Print summary table of local-bench scoring results."""
    sc = rjson(osp.join(bench_dir(a.set, a.model), 'score.json'), {}) or {}
    if not sc:
        print(f'report: no score for {a.set}/{a.model} (local bench score first)'); return 1
    rows = summary(sc)
    if a.evidence:
        write_evidence(a, sc)
    if a.bytier:
        return report_tiers(a, sc)
    if a.json:
        print(json.dumps(rows)); return 0
    print(f'{a.set} on {a.model} ({mode_of(sc)}): {sum(r["accepted"] for r in rows)}/{sum(r["n"] - r["infra"] for r in rows)} accepted ({sum(r["infra"] for r in rows)} infra)')
    dl = lm().STEP_SEC
    print(f'{"role":22} {"tier":10} {"n":>3} {"accept":>7} {"prod":>5} {"p50 s":>7} {"p90 s":>7} {"badJSON":>8} {"repair":>7} {"toolTxt":>8} {"timeout":>8} {"client":>7} {"infra":>6}')
    for r in rows:   # prod: what a workflow step takes (fence stripped); p90! a step unit over the step deadline
        slow = '!' if ':' in str(r['role']) and (r['p90'] or 0) > dl else ''
        print(f'{r["role"]:22} {r["tier"]:10} {r["n"]:3} {pct(r["rate"]):>7} {pct(r.get("prodRate")):>5} {str(r["p50"]):>7} {str(r["p90"]) + slow:>7} {r["badJson"]:8} {r["repairable"]:7} {r["toolText"]:8} {r["timeouts"]:8} {r.get("clientErr", 0):7} {r["infra"]:6}')
    return 0


def report_tiers(a, sc):
    """Per cloud tier (the model that recorded the reference: opus / sonnet / haiku): the local accept rate against that output,
    and per unit whether it is within models.local.bench.withinPoints of it (the recorded output = 100)."""
    within, td, units = int((cfg().get('bench') or {}).get('withinPoints') or 15), osp.join(bench_dir(a.set), 'tasks'), runon_units()
    by = {}
    base = cloud_rates(a.set)
    for tid, s in sc.items():
        if is_infra(s):
            continue   # infra fails are no evidence
        m = rjson(osp.join(td, tid, 'meta.json'), {}) or {}
        t = s.get('cloudTier') or m.get('cloudTier') or tier_of(m.get('tier'), tiers())
        u = bench_unit(m, units) or str(s.get('role'))
        e = by.setdefault(t, {}).setdefault(u, [0, 0])
        e[0] += bool(s['accepted'])
        e[1] += 1
    rows = []
    for t, us in sorted(by.items()):
        acc, n = sum(x[0] for x in us.values()), sum(x[1] for x in us.values())
        ok = sorted(u for u, (x, y) in us.items() if 100 * x / y >= base.get(u, 100) - within)   # against the cloud's own rerun when there is one
        rows.append({'tier': t, 'n': n, 'accepted': acc, 'rate': round(100 * acc / n) if n else None, 'units': len(us), 'within': ok,
                     'unitRates': {u: round(100 * x / y) for u, (x, y) in sorted(us.items())}})
    if a.json:
        print(json.dumps({'set': a.set, 'model': a.model, 'withinPoints': within, 'tiers': rows})); return 0
    print(f'{a.set} on {a.model} vs the recorded cloud output per tier (= 100; a unit qualifies within {within} points):')
    for r in rows:
        print(f"  {r['tier']:9} {r['accepted']:3}/{r['n']:<3} {pct(r['rate']):>5}  {len(r['within'])}/{r['units']} units within: {', '.join(r['within']) or '-'}")
    return 0


def last_baseline(st, model):
    """The newest <model>_<MMDD> (or _<yyyymmdd>) snapshot of this set with a score: diff's default -Against."""
    sd = bench_dir(st)
    hits = [d for d in (os.listdir(sd) if osp.isdir(sd) else []) if re.fullmatch(re.escape(re.sub(r'[^\w.-]', '_', model)) + r'_\d{4}(\d{4})?', d)
            and osp.exists(osp.join(sd, d, 'score.json'))]
    return max(hits, key=lambda d: osp.getmtime(osp.join(sd, d, 'score.json')), default='')


def cmd_baseline(a):
    """Record current benchmark scores as the baseline snapshot for set/model."""
    src = bench_dir(a.set, a.model)
    if not osp.exists(osp.join(src, 'score.json')):
        print(f'baseline: no score for {a.set}/{a.model} (local bench score first)'); return 1
    name = f"{re.sub(r'[^\w.-]', '_', a.model)}_{datetime.date.today().strftime('%m%d')}"
    dst = bench_dir(a.set, name)
    if osp.exists(dst) and not a.force:
        print(f'baseline: {a.set}/{name} exists: -Force replaces it'); return 1
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    print(f'baseline {a.set}/{name}: {len(rjson(osp.join(dst, "score.json"), {}) or {})} scored id(s) from {a.model} ({dst})')
    return 0


def cmd_diff(a):
    """Compare current benchmark scores against a baseline model or snapshot."""
    if not a.against:
        a.against = last_baseline(a.set, a.model)
        if not a.against:
            print(f'diff: no baseline of {a.model} in {a.set} (local bench baseline -Model {a.model}, or -Against <model>)'); return 1
    s1, s2 =(rjson(osp.join(bench_dir(a.set, m), 'score.json'), {}) or {} for m in (a.model, a.against))
    if not s1 or not s2:
        print(f'diff: a score is missing ({a.model}: {len(s1)}, {a.against}: {len(s2)})'); return 1
    both = sorted(set(s1) & set(s2))
    if mode_of({i: s1[i] for i in both}) != mode_of({i: s2[i] for i in both}):
        print(f'diff: {a.model} ran {mode_of(s1)}, {a.against} ran {mode_of(s2)}: no diff across modes (rerun one in the other mode)'); return 1
    r1 ={r['role']: r for r in summary({i: s1[i] for i in both})}
    r2 = {r['role']: r for r in summary({i: s2[i] for i in both})}
    judged = lambda s: s['outcome'] is not None and s['rc'] in ('0', 'timeout')   # an infra fail never flips
    flips = [(i, s1[i]['accepted'], s2[i]['accepted']) for i in both if judged(s1[i]) and judged(s2[i]) and s1[i]['accepted'] != s2[i]['accepted']]
    if a.json:
        print(json.dumps({'roles': [{'role': k, a.model: r1[k], a.against: r2.get(k)} for k in r1], 'flips': flips})); return 0
    print(f'{"role":22} {"tier":10} {a.model[:18]:>18} {a.against[:18]:>18}   (accept %, p50 s; {len(both)} common ids)')
    for k in r1:
        x, y = r1[k], r2.get(k) or {}
        print(f'{k:22} {x["tier"]:10} {pct(x["rate"]) + " " + str(x["p50"]):>18} {pct(y.get("rate")) + " " + str(y.get("p50")):>18}')
    for i, x, y in flips:
        print(f'  flip {i}: {a.model} {"accepted" if x else "rejected"}, {a.against} {"accepted" if y else "rejected"}')
    return 0


def main(argv):
    """CLI entrypoint for `crafty.py local bench` subcommands."""
    ap = argparse.ArgumentParser(prog='crafty.py local bench', add_help=True)
    ap.add_argument('verb', choices=['build', 'run', 'score', 'report', 'diff', 'coverage', 'runon', 'baseline', 'merge', 'deny-tool'])
    ap.add_argument('-Shape', '--shape', dest='shape', choices=['replay', 'production'], default='replay')
    ap.add_argument('-Cloud', '--cloud', dest='cloud', default='')
    ap.add_argument('-Set', '--set', dest='set', default='')
    ap.add_argument('-Curate', '--curate', dest='curate', type=int, default=0)
    ap.add_argument('-Keep', '--keep', dest='keep', default='pilot,opus,gaps')
    ap.add_argument('-Unfreeze', '--unfreeze', dest='unfreeze', action='store_true')
    ap.add_argument('-ByTier', '--by-tier', dest='bytier', action='store_true')
    ap.add_argument('-Add', '--add', dest='add', action='store_true')
    ap.add_argument('-Min', '--min', dest='min', type=int, default=3)
    ap.add_argument('-Write', '--write', dest='write', default='')
    ap.add_argument('-WriteRunonEvidence', '--write-runon-evidence', dest='evidence', action='store_true')
    ap.add_argument('-Model', '--model', dest='model', default='')
    ap.add_argument('-Against', '--against', dest='against', default='')
    ap.add_argument('-Roles', '--roles', dest='roles', default='')
    ap.add_argument('-Ids', '--ids', dest='ids', default='')
    ap.add_argument('-N', '--n', dest='n', type=int, default=4)
    ap.add_argument('-Since', '--since', dest='since', default='')
    ap.add_argument('-Transcripts', '--transcripts', dest='transcripts', default='')
    ap.add_argument('-Agent', '--agent', dest='agent', default=os.environ.get('CLAUDE_AGENT') or 'main')
    ap.add_argument('-TimeoutSec', '--timeoutsec', dest='timeoutsec', type=int, default=0)   # 0: the step deadline a workflow step gets (local_model.STEP_SEC)
    ap.add_argument('-Judge', '--judge', dest='judge', default='')
    ap.add_argument('-Degrade', '--degrade', dest='degrade', default='')
    ap.add_argument('-Force', '--force', dest='force', action='store_true')
    ap.add_argument('-Json', '--json', dest='json', action='store_true')
    a = ap.parse_args(argv)
    if a.verb == 'deny-tool':
        return cmd_deny_tool(a)
    a.timeoutsec = a.timeoutsec or lm().STEP_SEC
    a.roles = [x for x in re.split(r'[,\s]+', a.roles) if x]
    a.ids = [x for x in re.split(r'[,\s]+', a.ids) if x]
    a.sets = [x for x in re.split(r'[,\s]+', a.set) if x] if a.verb == 'coverage' else []   # coverage without -Set: every set
    a.set = a.set or default_set()
    if a.verb in ('run', 'score', 'report', 'diff', 'baseline', 'merge') and not a.model and not a.cloud:
        a.model = str(cfg().get('defaultModel') or '')
        if not a.model:
            print(f'{a.verb}: -Model <served id> or models.local.defaultModel'); return 2
    if a.ids and a.verb == 'run':
        a.force = True   # named ids: a repro re-runs them
    if a.verb == 'build' and a.degrade:
        return cmd_degrade(a)
    if a.verb == 'build' and a.curate:
        return cmd_curate(a)
    if a.verb != 'run' and a.cloud:   # score / report the cloud rerun by its store name
        a.model = f'cloud-{a.cloud}'
    return {'build': cmd_build, 'run': cmd_run, 'score': cmd_score, 'report': cmd_report, 'diff': cmd_diff, 'coverage': cmd_coverage, 'runon': cmd_runon,
            'baseline': cmd_baseline, 'merge': cmd_merge}[a.verb](a)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
