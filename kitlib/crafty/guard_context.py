"""guard_context.py: guard_client.py's context rules (Read and its images, SQL, Glob, Grep, WebFetch; owner 2026-11-22: big whole-file Reads and
wide SQL results filled agents' context). guard_client.context() runs this file in a module bound to the running client as `gc`: its
state (HOOK, KIT, REWRITE) and the names tests patch (param, deny, cache_dir, _in_repo, _runtime_hits) stay one copy, never a second import.
Usage: none (guard_client.py loads it; guard_client.<name> resolves its names). Exit codes: none (library).
Sections: L13-364 read · L367-428 sql · L431-586 search · L589-757 index
"""
import hashlib, json, os, re, sys, time
import os.path as osp

gc = None   # the running guard_client module: guard_client.context() sets it after this file runs


# ---- read: the read log, images, secret files, ranges, path notes
def seen_lines(who, ext, key, rec=None):
    """One agent's read log (guard-reads/<who><ext>): its prior lines whose part before a tab equals key; rec (when given) appended; a new session prunes (48 h)."""
    cache = gc.cache_dir()
    if not cache:
        return []
    log = osp.join(cache, 'guard-reads', re.sub(r'[^\w.-]', '_', who) + ext)
    try:
        with open(log, encoding='utf-8') as h:
            seen = h.read()
    except OSError:
        seen = ''
    if not seen:
        for d in ('guard-reads', 'shot-view', 'masked-view'):
            try:
                for x in os.listdir(osp.join(cache, d)):
                    fx = osp.join(cache, d, x)
                    if os.stat(fx).st_mtime < time.time() - 172800:
                        os.unlink(fx)
            except OSError:
                pass
    if rec is not None:
        try:
            os.makedirs(osp.dirname(log), exist_ok=True)
            with open(log, 'a', encoding='utf-8', newline='\n') as h:
                h.write(rec + '\n')
        except OSError:
            pass
    return [x for x in seen.split('\n') if x.split('\t', 1)[0] == key]


def image_rule(f, who, again=False):
    """A screenshot costs ~2k tokens per read: its browser.viewScale copy first, never the same unchanged image twice in a session;
    again (limit set): the full image, one more look at an unchanged one (3 checky agents re-read one 3-5x with limit: 1, supervise 2026-12-09)."""
    cache = gc.cache_dir()
    if not cache:
        return
    try:
        mt = os.stat(f).st_mtime * 1000
    except OSError:
        return
    rf = osp.abspath(f).lower()
    view = osp.join(cache, 'shot-view', hashlib.sha1(rf.encode('utf-8')).hexdigest()[:10] + '-' + re.sub(r'\.\w+$', '', re.sub(r'^.*[\\/]', '', f)) + '.jpg')   # ui_checks view_copy: same key
    if rf != view.lower() and not again:
        try:
            if os.stat(view).st_mtime * 1000 >= mt - 5000:
                vk = f'{osp.abspath(view).lower()}|{int(os.stat(view).st_mtime * 1000 + 0.5)}'   # the copy is counted like an image read: never the same one again
                if who and seen_lines(who, '.txt', vk):
                    gc.deny(f'kit guard: you already read this screen ({view}) in this session (unchanged; its image is in your context): use what you saw or noted (crafty.py checkpoint -Notes)')
                if who:
                    seen_lines(who, '.txt', vk, vk)
                gc.REWRITE['file_path'] = view   # runs as the smaller copy: a deny cost 51 retries in 2 h (bossy audit 2026-12-14)
                return f'kit guard: ran as the smaller copy {view} (browser.viewScale, ~40% fewer image tokens); the full image (small text): the same Read with limit: 1'
        except OSError:
            pass
    key = f'{rf}|{int(mt + 0.5)}'
    n = len(seen_lines(who, '.txt', key)) if who else 0
    if n > int(again):
        gc.deny(f'kit guard: you already read {f} {n}x in this session (unchanged; its image is in your context): use what you saw or noted (crafty.py checkpoint -Notes)'
             + ('' if again else '; to look again (after a compaction, a detail): Read it with limit: 1, once'))
    if who:
        seen_lines(who, '.txt', key, key)


SECRET_WAYS = ("Instead: names + tenants: pokey.py user list -Target <t> · a call: pokey.py api -Target <t> -As <login> -Method GET -Path '/...' · "
               "a browser: b.session(target=..., as_=...) · an app: pokey.py ui login -Target <t> -As <login> · none fits: pokey.py user create -Target <t> "
               "-Name <login> -Role <role> · keys: kitbag.py audit config")


def secret_paths():
    """_kit.vendors.secret_store.secret_paths() without the vendor imports: targets.local.json + secrets.<store>.paths, as
    lowercase '/' paths (a relative one: also under the kit, and any folder's tail); unreadable settings: targets.local.json alone."""
    ps = ['skills/pokey/targets.local.json']
    try:
        kc = gc._kc()
        cfg_at, cfg = kc.cfg_at, kc.kit_config(gc.KIT)
        more = cfg_at(cfg, f"secrets.{str(cfg_at(cfg, 'secrets.store') or 'file').lower()}.paths") or []
        ps += [more] if isinstance(more, str) else list(more)
    except Exception:   # noqa: BLE001 - the default file stays denied
        pass
    ps = [osp.expanduser(str(x)) for x in ps if x]
    ps += [osp.join(gc.KIT, x) for x in ps if not osp.isabs(x)]   # '../keys.json': next to the kit
    return [p for p in dict.fromkeys(osp.normpath(x).replace('\\', '/').strip('/').lower() for x in ps) if p not in ('', '.') and not p.startswith('../')]


PRIVATE = re.compile(r'(?i)(^|[._-])local\.\w+$|\.local\.|^\.env|\.env$|^\.(netrc|npmrc|pypirc|pgpass|my\.cnf|git-credentials)$|^environ$|credential|secret|'
                     r'\.(pem|key|pfx|p12|p8|ppk|jks|keystore)$|^id_[a-z0-9_]+$|\.env\.|(^|[._-])tokens?\.json$|^\.claude\.json$|mcp[\w.-]*\.json$|^\.htpasswd$|^\.dockercfg$')


def private_name(f, stores=None):
    """A file whose text no rewritten or freed read may print: the secret store's (by name), *.local.*, .env, keys. stores: secret_paths()
    read once by a caller with many names (each read copies the config)."""
    n = re.split(r'[\\/]', str(f))[-1].rstrip('. ').lower()
    return bool(PRIVATE.search(n)) or bool(re.search(r'(?i)[\\/]\.(aws|kube|docker|ssh|gnupg)[\\/]', str(f))) or any(n == p.rsplit('/', 1)[-1] for p in (secret_paths() if stores is None else stores))


def private_reader(j):
    """True for the coordinator (the main session, no agent) and a kitty: the only readers of a private file (owner 2026-12-23). Only the harness's own
    fields count (session_id, agent_id, agent_type, transcript_path: Claude Code 2.1.357 sets the agent fields in every subagent's payload), never an
    environment variable, the command or a file; a payload without them, or a type it does not know, is no reader. KIT_PRIVATE_READER, whatever
    its value, only takes the right away: a session started from an agent's shell (kit_admin.mark_shells) or by crafty.py local."""
    if 'KIT_PRIVATE_READER' in os.environ:
        return False
    j = j if isinstance(j, dict) else {}
    kind = j.get('agent_type')
    if kind or j.get('agent_id'):
        return kind == 'kitty'
    return bool(j.get('session_id')) and not re.search(r'(?i)[\\/]subagents[\\/]', str(j.get('transcript_path') or ''))


def private_tier(f):
    """'store' | 'values' | '' of a file (_kit.private_files.tier); a harmless name costs no import."""
    if not f or not (private_name(f) or osp.exists(f) and private_name(osp.realpath(f))):
        return ''
    return _files().tier(f, secret_paths())


def _files():
    if osp.dirname(gc.HERE) not in sys.path:
        sys.path.append(osp.dirname(gc.HERE))
    from _kit import private_files
    return private_files


def private_why(f, tier='values'):
    """The refusal of every tool: who may read it, and the route for this file."""
    env = f"python -X utf8 {gc.KIT.replace(chr(92), '/')}/kitlib/crafty/crafty.py env"
    mark = ' This session was started from an agent shell (KIT_PRIVATE_READER is set): start it from your own terminal.' if 'KIT_PRIVATE_READER' in os.environ else ''
    if tier == 'store':
        return f'kit guard: {f} holds test logins and secrets (secrets.store): only the coordinator and kitty read it (rule private-file). {SECRET_WAYS}{mark}'
    return (f'kit guard: this would show {f}, a file with secrets: only the coordinator and kitty read it (rule private-file). Its keys, plain values and '
            f'<masked> secrets: Read it (the masked view comes back) or {env} show -File <file> [-Key <key>]; a key: {env} set -File <file> -Key <key> -Value <value> | '
            '-FromStore <secret name> | -FromFile <file>; a new one: cp its .env.example; a CLI that prints secrets: pipe it into env show -File -; '
            "git grep, diff, show, log -p: name the commits, leave the file out (-- ':!<file>', from the repo's top ':!/<file>'); masked: crafty.py diff. "
            'Free: ls, test -f, stat, rm, git status / add. A value you need: ask the coordinator to use it, never for the value' + mark)


def masked_copy(f):
    """The file's masked view as a cache file (the Read or Grep of an agent that may not see its values runs on it)."""
    pf = _files()
    try:
        text = pf.view(pf._text(f), pf.leaf_of(f))
    except (OSError, ValueError) as e:
        text = f'{pf.MASK}: no view ({e if type(e) is ValueError else type(e).__name__})'
    to = osp.join(gc.cache_dir(), 'masked-view', hashlib.sha1(osp.abspath(f).lower().encode('utf-8')).hexdigest()[:10] + '.txt')
    os.makedirs(osp.dirname(to), exist_ok=True)
    tmp = f'{to}.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as h:
        h.write(text + '\n')
    os.replace(tmp, to)
    return to


def _at(f, cwd=''):
    """A tool's path as it opens it: ~, Git Bash's /d/, relative to the call's folder."""
    f = re.sub(r'^/([A-Za-z])(?=/|$)', r'\1:', osp.expanduser(str(f))) if os.name == 'nt' else osp.expanduser(str(f))
    return osp.normpath(osp.join(cwd or os.getcwd(), f))


def private_rule(j):
    """Read of a private file by any other agent: the store denied, a file with secrets read as its masked view. -> (tool input, note)."""
    ti = j.get('tool_input') or {}
    f = str(ti.get('file_path') or '')
    if not f or private_reader(j) or not (tier := private_tier(_at(f, str(j.get('cwd') or '')))):
        return ti, ''
    if tier == 'store' or not gc.cache_dir():
        gc.deny(private_why(f, tier))
    gc.REWRITE['file_path'] = masked_copy(_at(f, str(j.get('cwd') or '')))
    return dict(ti, **gc.REWRITE), f'kit guard: {f} holds secrets: this is its masked view (line numbers are the view\'s); set a key: crafty.py env set -File <file> -Key <key> -Value <value> (rule private-file)'


def _scan_range(f, size, frm, upto, cap=0):
    """(lines, bytes, fit, big) of a range, long lines in full (Read returns them whole: a 41-line range of 35 KB cost 8.9k tokens); fit: its
    leading lines within cap bytes, big: the first line alone over it (0 none); past KIT_GUARD_SCAN_MB scanned: sized by the mean line seen, fit None."""
    n, by, lb, lines, seen, done, fit, big = 1, 0, 0, 0, 0, False, 0, 0
    scan_max = (float(os.environ.get('KIT_GUARD_SCAN_MB') or 0) or 64) * 1024 * 1024
    with open(f, 'rb') as h:
        while not done and seen < scan_max:
            buf = h.read(1 << 20)
            if not buf:
                break
            i = 0
            while i < len(buf):
                j = buf.find(b'\n', i)
                seg = (j if j >= 0 else len(buf) - 1) - i + 1
                if n >= frm:
                    lb += seg
                    if j >= 0:
                        lines += 1
                        by += lb
                        if cap and not big and lb + 8 > cap:
                            big = n
                        if cap and fit == lines - 1 and by + 8 * lines <= cap:
                            fit = lines
                        lb = 0
                if j < 0:
                    break
                n += 1
                i = j + 1
                if n >= upto:
                    done = True
                    break
            seen += len(buf)
    if not done and seen < size:
        lines = upto - frm
        by, lb, fit = round(lines * seen / n), 0, None
    return lines, by + lb, fit, big


def outline(f):
    """(lines before the first function, 'name a..b' of every function and of longer code outside them) of a Python file, None for another file or under 5 functions: a whole Read
    over the cap printed its first lines, 60% of them functions the agent never named again (kitty-read-cut, 12-23)."""
    if not f.lower().endswith('.py') or osp.getsize(f) > 500_000:   # ast.parse: ~250 MB of memory a MB of source
        return None
    if osp.dirname(gc.HERE) not in sys.path:
        sys.path.append(osp.dirname(gc.HERE))
    try:
        from bossy.ctx_hook import spans
        ds = spans(f)
        with open(f, 'rb') as h:
            total = len(h.read().splitlines())
    except Exception:   # noqa: BLE001 - no outline: the capped Read as before
        return None
    head = min(max(ds[0][0] - 1, 1), 60) if ds else 0
    parts, end = [], head
    for a, b, n in [*ds, (total + 1, 0, '')]:
        if a - end > 10:   # a table, a long head, functions under an if: told, never silent
            parts.append(f'(other code) {end + 1}..{a - 1}')
        if n:
            parts.append(f'{n} {a}..{b}')
        end = max(end, b)
    text = ' · '.join(parts)
    if len(ds) < 5 or len(text) > 7000:   # a hook's text is cut at 10,000 characters
        return None
    return head, text


def read_rule(ti, who=''):
    """Enforce read limits on secret files, duplicate screenshot reads, oversized kit scripts, and token budgets."""
    f = str(ti.get('file_path') or '')
    if f and re.search(r'(?i)\.(png|jpe?g|webp)$', f):
        note = image_rule(f, who, ti.get('limit') is not None)
        if note:
            return note
    if not f or ti.get('pages') or re.search(r'(?i)\.(png|jpe?g|gif|webp|bmp|ico|svg|pdf|ipynb)$', f):
        return None
    max_l, max_kb, max_t = gc.param('guard.readMaxLines'), gc.param('guard.readMaxKB'), gc.param('usage.context.bigResultTokens')
    kb = lines = nbytes = big = 0
    fit_n = None
    bpt = 3 if f.lower().endswith('.json') else 4   # JSON tokenizes at ~3 bytes a token (a 22 KB spec.json Read cost 8.3k tokens)
    cap_b = min(max_t * bpt if max_t else 1e12, max_kb * 1024 if max_kb else 1e12)
    ranged = ti.get('offset') is not None or ti.get('limit') is not None
    try:
        frm = max(1, int(float(ti.get('offset') or 1)))
        upto = frm + (int(float(ti.get('limit') or 0)) if ti.get('limit') is not None else 2000)   # no limit: the Read tool's 2000 lines
    except (TypeError, ValueError):
        frm, upto = 1, 2001
    rf, byp = osp.abspath(f), gc.bypass() and not private_name(f) and not private_name(osp.realpath(f))
    # a kit script is run, not read (owner 2026-11-26): the live kit's only (a kit worktree's copy is kitty's and revy's work)
    whole = ti.get('limit') is None and frm <= 1   # offset 1 with no limit reads it all
    if whole and rf.lower().startswith(gc.KIT.lower() + os.sep) and re.match(r'(?i)^(skills|kitlib|workflows|scripts)[\\/](?!.*node_modules[\\/]).*\.(ps1|py|m?js)$', rf[len(gc.KIT) + 1:]):
        cap = gc.param('guard.kitScriptLines')
        try:
            with open(f, 'rb') as h:
                n = h.read().count(b'\n')
        except OSError:
            return None
        if cap and n > cap:
            if byp:
                gc.REWRITE['limit'] = 40
                return f'kit guard: a kit script ({n} lines) is run, not read whole: its top 40 lines shown (usage, verbs, Sections: map); then Read only the section you need'
            gc.deny(f'kit guard: {f} is a kit script ({n} lines): run it, never read it whole: Read limit 40 (usage, verbs, Sections: map), then only the section you need')
    try:
        st = os.stat(f)
        if not osp.isfile(f):
            return None
        if not ranged:
            nbytes, kb = st.st_size, int(st.st_size / 1024 + 0.5)
            if not (max_kb and kb > max_kb):   # size first: a huge log is never read here
                with open(f, 'rb') as h:
                    lines = h.read().count(b'\n')
        else:
            lines, nbytes, fit_n, big = _scan_range(f, st.st_size, frm, upto, int(cap_b))
            kb = int(nbytes / 1024 + 0.5)
    except OSError:
        return None
    tok = int((nbytes + 8 * lines) / bpt + 0.5)   # lib/usage.py's sizing: text + a line-number prefix per line, / bytes per token
    fit = int(min(max_l or 1e9, cap_b // (nbytes / lines + 8) if fit_n is None else fit_n)) if ranged and lines and nbytes else 0
    log_t = gc.param('usage.context.logTokens')   # a whole build / test log: asked for by its failure lines, never cut (the failure sits at the end)
    if whole and log_t and tok > log_t and re.search(r'(?i)\.(log|out)$|(?<![a-z0-9])(?:build|tests?)(?:[-_](?:log|output|out|results?|full|last))+\.txt$|[\\/](?:build|test)\.txt$|[\\/](check-logs|kit-tests-fail)[\\/]', f):
        with open(f, 'rb') as h:   # the whole file's lines: a size or range scan stops early
            total = sum(b.count(b'\n') for b in iter(lambda: h.read(1 << 20), b''))
        gc.deny(f'kit guard: {f} is a build / test log of ~{tok} tokens (usage.context.logTokens {gc._js(log_t)}): Grep it for fail|error|exception|traceback|not ok|ERR! '
                f'(output_mode content, -i, -n, -C 3), or Read its end: offset {max(1, total - 119)} limit 120; any other part: Read with offset and limit')
    if (max_l and lines > max_l) or (max_kb and kb > max_kb) or (max_t and tok > max_t):
        if not ranged and not f.lower().endswith('.json') and byp:   # a JSON's first lines say little: its tree instead
            fit = int(min(max_l or 1e9, _scan_range(f, st.st_size, 1, int(max_l or 2000) + 1, int(cap_b))[2] or 0))
        if fit and byp and ti.get('limit') is None and who:   # no limit: the same start read again and again is counted as below
            key, again = f'{rf.lower()}|{int(st.st_mtime)}@cut{frm}', max(3, int(gc.param('usage.context.rereadWatch') or 3))
            byp = len(seen_lines(who, '.whole.txt', key, key)) + 1 < again
        if fit and byp and whole and (o := outline(f)) and o[0] < fit:
            gc.REWRITE['limit'] = o[0]
            return (f'kit guard: lines 1-{o[0]} shown of {osp.basename(f)} (whole: ~{tok} tokens). The rest, name first..last line: {o[1]}. '
                    'Read the ranges you need (offset / limit), several in one message')
        if fit and byp:   # a deny cost a turn and the same Read again (24 h: 97 of them)
            gc.REWRITE['limit'] = fit
            return (f'kit guard: lines {frm}-{frm + fit - 1} shown (the cap; you asked for ~{tok} tokens): '
                    f'go on with Read offset {frm + fit} limit {fit}, only if you need it')
        rng = f' lines {frm}-{frm + lines - 1}' if ranged else ''
        long_line = f'line {big} alone is over the cap (Read returns it whole): Grep -o a pattern on it, or kitbag.py shape for a JSON'
        how = (f'Read offset {frm} with limit {fit} or less' + (f'; {long_line}' if big else '')) if fit else long_line if big else f'kitbag.py shape {f} prints its tree, then Grep the key you need or Read a range (a task spec: devtools.py spec show <task> --rules | --ids S1 | --part <name>)' if f.lower().endswith('.json') else "read its section map (top 40 lines; a .md without one: Grep '^#' for its headings) then the range you need (offset / limit)"
        gc.deny(f"kit guard: {f}{rng} is {f'{lines} lines / ' if lines else ''}{kb} KB / ~{tok} tokens (cap {gc._js(max_l)} lines / {gc._js(max_kb)} KB / {gc._js(max_t)} tokens): {how}")
    hint, top = None, b''   # a whole Read of a mapped file (owner 2026-12-08: lazy loading): one line, never a block
    if whole and lines > 40:
        try:
            with open(f, 'rb') as h:
                top = b''.join(h.readline() for _ in range(40))
        except OSError:
            pass
    if re.search(rb'(?m)^(?:#|//)?\s*Sections: L\d+(?:-\d+)? ', top):
        hint = f'kit guard: {osp.basename(f)} has a Sections: map in its top lines: next time Read only the section you need'
    # whole re-reads: a note one read before usage.context.rereadWatch, a deny from it (notes alone left 4 agents at 3+ re-reads, supervise 2026-12-06);
    # an open-ended Read (no limit) counts per offset: offset 1 is whole (checky polled task .output files with offset 1, supervise 2026-12-09)
    rr_w = gc.param('usage.context.rereadWatch')
    if (ranged and ti.get('limit') is not None) or not who or not rr_w:
        return hint
    rr_w = max(3, int(rr_w))   # learned value: a deny never before the 3rd whole read (the note needs the read before)
    key, what = rf.lower() + (f'@{frm}' if frm > 1 else ''), 'whole Read' if frm <= 1 else f'Read from line {frm}'
    prev = seen_lines(who, '.whole.txt', key)
    n, seen_n = len(prev) + 1, ([int(x.split('\t')[1]) for x in prev if re.match(r'^[^\t]*\t\d+$', x)] or [None])[-1]
    if n >= rr_w:
        at = f'Read offset {frm + seen_n} (the lines after your last read; {lines} now)' if seen_n is not None else f'Read only its new lines (offset / limit; {lines} now)'
        gc.deny(f'kit guard: {what} {n} of {f} by you (Reads with a limit are not counted): a growing log or task output: {at}, or wait on it with Monitor; '
             'any other file: use the facts you noted (crafty.py checkpoint -Notes) or Read the range you need (offset / limit)')
    seen_lines(who, '.whole.txt', key, f'{key}\t{lines}')
    if n > 1 and n >= rr_w - 1:
        return (f'kit guard: {what} {n} of {osp.basename(f)} ({lines} lines now; number {gc._js(rr_w)} is denied): a growing log: next time Read offset {frm + lines} '
                'or Monitor; else note its facts (crafty.py checkpoint -Notes), then ranges')
    return hint


def path_notes(f, who, agent_type):
    """The path notes of a Read (_kit.notes.inject_path); the notes index lists none (or no index yet): no import, ~1 ms; never blocks a Read."""
    try:
        with open(osp.join(gc.cache_dir() or '?', 'notes-index.json'), encoding='utf-8') as h:
            if not f or not who or not json.load(h).get('path'):
                return ''
        sys.path.insert(0, osp.dirname(gc.HERE))
        from _kit import notes
        return notes.inject_path(f, who, str(agent_type or ''), gc.KIT)
    except Exception:
        return ''


# ---- sql: row and column caps of a SELECT
def _blank(t):
    """Paren bodies blanked (same length): the top level only (subqueries, CTE bodies return no rows to the agent)."""
    d, o = 0, []
    for ch in t:
        if ch == ')':
            d -= 1
        o.append(' ' if d > 0 else ch)
        if ch == '(':
            d += 1
    return ''.join(o)


def sql_rule(ti):
    """Block un-limited SQL SELECT queries or wide SELECT * queries exceeding guard.sqlMaxRows."""
    q0 = str(ti.get('query') or ti.get('sql') or ti.get('statement') or '')
    if not q0.strip():
        return
    q1 = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`", 'x', q0)
    q1 = re.sub(r'--[^\n]*|#[^\n]*|/\*[\s\S]*?\*/', ' ', q1).strip()
    sh = re.match(r'(?i)^show\s+(?:full\s+)?(databases|schemas|tables)\b(.*)$', q1, re.S)   # a bare tenant list was ~12k tokens (223 calls to 12-17)
    if sh and not re.search(r'(?i)\b(like|where)\b', sh.group(2)):
        gc.deny(f"kit guard: SHOW {sh.group(1).upper()} lists every one: filter it, e.g. SHOW {sh.group(1).upper()} LIKE '%<part>%'")
    if not re.match(r'(?i)^\(?\s*(select|with)\b', q1):
        return
    base = q1
    m = _blank(base)
    if not re.sub(r'[()\s;]', '', m):   # the whole query in parens
        base = re.sub(r'^\(\s*|\s*\)\s*;?\s*$', '', q1)
        m = _blank(base)
    q, mx = re.sub(r'\(\s*\)', '()', m), gc.param('guard.sqlMaxRows')
    lim = re.search(r'(?i)\blimit\s+(?:\d+\s*,\s*)?(\d+)\s*(?:offset\s+\d+\s*)?(?:for\s+update\s*|lock\s+in\s+share\s+mode\s*)?;?\s*$', q)
    star = int(gc.param('guard.sqlStarRows'))
    if re.search(r'(?i)\bselect\s+(?:distinct\s+)?(?:[\w]+\.)?\*', q) and not (lim and int(lim.group(1)) <= star):
        gc.deny(f'kit guard: SELECT * pulls every column into your context: name the columns you need (DESCRIBE <table> first), or look at a few rows with LIMIT <= {star}')
    sels = list(re.finditer(r'(?is)\bselect\s+(?:distinct\s+)?([\s\S]*?)\bfrom\b', m))
    s0, s1 = sels[-1].span(1) if sels else (0, -1)
    items, tops, at = [], [], s0
    for i in range(s0, s1 + 1):
        if i == s1 or m[i] == ',':
            items.append(base[at:i])
            tops.append(m[at:i])   # paren bodies blanked: SUM(EXISTS(SELECT ..)) stays one aggregate
            at = i + 1
    if lim:
        if mx and int(lim.group(1)) > mx:
            gc.deny(f'kit guard: LIMIT {lim.group(1)} is over {gc._js(mx)} rows (guard.sqlMaxRows): aggregate (COUNT, GROUP BY) or page with a smaller LIMIT')
        cap, rows = int(gc.param('usage.context.bigResultTokens') or 0), int(lim.group(1))
        width = 8 * max(1, len(items)) + sum(int(n) // 4 for x in items for n in re.findall(r'(?i)\b(?:left\s*\(|substr(?:ing)?\s*\([\s\S]*,)[\s\S]*,\s*(\d+)\s*\)', x))   # ~8 tokens a cell, a cut text its length
        if not cap or rows * width <= cap:
            return None
        why = f'LIMIT {rows} x {len(items)} columns is ~{rows * width} tokens (usage.context.bigResultTokens)'
        fit, end = max(1, cap // width), re.search(r'(?i)\blimit\s+(?:(\d+)\s*,\s*)?(\d+)(?:\s+offset\s+(\d+))?\s*;?\s*$', q0)
        if not end or fit >= rows or re.search(r'--|#|/\*', q0) or not gc.bypass():   # a comment may hold the LIMIT found last
            return f'kit guard: {why}: fewer columns or a smaller LIMIT, or aggregate'
        gc.REWRITE[next(k for k in ('query', 'sql', 'statement') if ti.get(k))] = q0[:end.start(2)] + str(fit) + q0[end.end(2):]
        return f'kit guard: {why}: ran with LIMIT {fit}. {fit} rows back = CUT, more may exist: go on with a unique ORDER BY and OFFSET {int(end[1] or end[3] or 0) + fit}, or fewer columns; fewer rows back = all of them'
    if not sels or not mx:
        return None   # no FROM: one row; guard.sqlMaxRows 0: no row cap
    agg = r'(?i)\b(count|sum|min|max|avg|group_concat|bit_and|bit_or|std|stddev\w*|variance|var_(pop|samp))\s*\('
    if all(re.search(agg, t) or (re.search(agg, x) and not re.search(r'(?i)\bselect\b', x)) for x, t in zip(items, tops)) and not re.search(r'(?i)\bgroup\s+by\b', q):
        return   # every item an aggregate and no GROUP BY: one row
    gc.deny(f'kit guard: a row query without LIMIT can fill your context: add LIMIT <= {gc._js(mx)} (guard.sqlMaxRows), or aggregate (COUNT, GROUP BY ... LIMIT)')


# ---- search: Glob over the runtime tree, the Grep line cap, Markdown WebFetch
def glob_rule(ti, cwd=''):
    """Deny a Glob matching guard.globMaxHits+ runtime files (from the tree, inside it, or recursive from a folder above it): up to
    100 long paths, 6-11k tokens a call (usage -Context 12-15..12-21); a small folder lists whole (guard log 12-21: 21 denied **/* of item folders)."""
    segs = str(ti.get('pattern') or '').replace('\\', '/').split('/')
    i = next((n for n, s in enumerate(segs) if re.search(r'[*?[{]', s)), len(segs))   # the literal folders before the first wildcard
    lit = '/'.join(segs[:i])
    folder = osp.normpath(lit if osp.isabs(lit) else osp.join(str(ti.get('path') or cwd or os.getcwd()), lit)).replace('\\', '/')
    tail = '/'.join(segs[i:])
    if not tail:
        return None
    if osp.dirname(gc.HERE) not in sys.path:
        sys.path.append(osp.dirname(gc.HERE))
    from _kit.paths import runtime_dir
    rt, at = osp.join(osp.normcase(runtime_dir()), ''), osp.join(osp.normcase(osp.abspath(folder)), '')   # a drive root keeps one separator
    above = '**' in tail and rt.startswith(at) and not at.startswith(rt)
    repos = _child_repos(folder) if '**' in tail and re.search(r'[*?[{]', tail.split('/')[-1]) and not at.startswith(rt) else []   # **/<exact name>: one path a repo
    if len(repos) >= 2:   # a folder above several repos: up to 100 paths, 7-9k tokens (usage -Context 12-21: the workspace root)
        gc.deny(f'kit guard: Glob {tail} over {folder} walks {len(repos)} repos (~8k tokens): Glob in one, e.g. Glob pattern "{tail}" path {folder}/{repos[0]} '
             f"(repos: {', '.join(repos[:6])})")
    if above:
        import fnmatch
        down = _fold(osp.relpath(rt[:-1], folder).replace('\\', '/')).split('/')
        lead = lambda a: [_fold(s) for s in a.split('/')[:next((n for n, s in enumerate(a.split('/')) if '**' in s), None)] if s]   # up to the first segment holding ** (.r**/ is * there)
        if not any(all(fnmatch.fnmatchcase(d, s) for d, s in zip(down, lead(a))) for a in _brace_alts(tail)):
            return None   # its fixed lead (repo-*/**) never enters the runtime tree: no runtime hit, no walk
    if at.startswith(rt) or above:
        rel = _fold(osp.relpath(folder, rt).replace('\\', '/')) if not above else ''
        rel = '' if rel == '.' else rel
        idx = None if rel.count('/') >= 2 else _runtime_index(rt[:-1], _index_stale(rt[:-1], rel))   # 3+ deep or no fresh index: the live walk
        bound = _index_bound(idx, rel, tail) if idx is not None else None   # an upper bound: index names its last part matches
        cap = glob_max_hits()
        if bound is not None and sum(bound.values()) < cap:
            return None
        exact = bound is not None and re.fullmatch(r'(\*\*/)+[^/]+', tail) and not rel   # **/<name part> over the whole tree: the bound is the count
        hits = bound if exact else gc._runtime_hits(folder, tail, rt[:-1] if above else folder)
        if hits is None or sum(hits.values()) >= cap:   # out of time with a 60+ bound: refused, never let through
            src = hits if hits is not None else bound
            top = ', '.join(f'{k} ({n})' for k, n in src.most_common(3)) if src else 'a tree too big to count in time'
            nameless = not re.search(r'[\w-]', re.sub(r'\.[\w{},]+$', '', tail.split('/')[-1]))
            fix = (f'that count is the overview: Glob one folder named there with a name part, e.g. Glob pattern "**/*<name>*.json" path {folder}/<folder>'
                   if nameless else 'narrow the folder (your own: crafty.py dir -Agent <id>) or the name part')
            gc.deny(f'kit guard: Glob {tail} over {folder} matches {"up to " if hits is None else ""}{cap}+ runtime files (most under {top}; ~8k tokens): {fix}')


def glob_max_hits():
    """guard.globMaxHits: the Glob tool lists up to 100 paths; 60 long runtime paths are ~5k tokens (usage -Context 12-18..12-21)."""
    return int(gc.param('guard.globMaxHits'))


def grep_rule(j):
    """A content Grep with no head_limit runs capped at guard.grepMaxLines (the tool's own default is 250; the tool prints its pagination line
    when cut). Lines past 60 were 18M token-calls in 2 days; capped calls paged again in 1% of cases (kitty-ctxcut-4). head_limit 0: all lines."""
    ti, note = private_grep(j)
    if note is None and (ti.get('output_mode') != 'content' or ti.get('head_limit') is not None):
        return ''
    p = osp.normpath(osp.abspath(str(ti.get('path') or j.get('cwd') or os.getcwd()))).replace('\\', '/').lower()
    ws = osp.normpath(osp.dirname(gc.KIT)).replace('\\', '/').lower().rstrip('/') + '/'
    known = (p + '/').startswith(ws) and not any(p == s or p.endswith('/' + s) for s in secret_paths())   # else the allow would skip a permission prompt or deny rule
    cap = int(gc.param('guard.grepMaxLines')) if known and ti.get('output_mode') == 'content' and ti.get('head_limit') is None else 0
    if cap <= 0 and note is None:
        return ''
    why = '; '.join(x for x in (note, f'guard.grepMaxLines {cap}' if cap > 0 else '') if x) or 'rule private-file'
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow' if known or gc.bypass() else 'ask', 'permissionDecisionReason': why,
                                              'updatedInput': dict(ti, head_limit=cap) if cap > 0 else ti, **({'additionalContext': note} if note else {})}},
                      ensure_ascii=False, separators=(',', ':')) + '\n'


GREP_NODES = 20000   # names one Grep's private-file look walks (~0.2 s); a larger tree: git's list, outside a repo private names are left out by pattern
_ANY = ['.env*', '*.env', '*.env.*', '.netrc', '.npmrc', '.pypirc', '.pgpass', '.my.cnf', '.git-credentials', '.htpasswd', '.dockercfg', '.claude.json', '*.pem', '*.key', '*.pfx', '*.p12', '*.p8', '*.ppk', '*.jks',
        '*.keystore', 'id_rsa*', 'id_dsa*', 'id_ecdsa*', 'id_ed25519*', 'credentials', 'credentials.*', '*.local.*', '{*[-_],}local.{json,yml,yaml,properties,txt,env,ini,conf,cfg,toml,xml,config,bat}', '*token.json', '*tokens.json', '*mcp*.json',
        '*{secret,credential}*.{json,yml,yaml,properties,txt,env,ini,conf,cfg,toml,csv}', '**/.aws/**', '**/.kube/**', '**/.docker/**', '**/.ssh/**', '**/.gnupg/**']


def _git_files(p):
    """The files a search of a git folder sees (tracked, or new and not ignored); None: no repo, a repo inside it, or no answer in 5 s."""
    import subprocess
    gc.kit_proc()   # no window
    try:
        r = subprocess.run(['git', '-C', p, 'ls-files', '-z', '-c', '-o', '--exclude-standard'], capture_output=True, timeout=5)   # param-ok: hang bound
    except (OSError, subprocess.SubprocessError):
        return None
    names = r.stdout.decode('utf-8', 'replace').split('\0')
    return None if r.returncode or any(n.endswith(('/', '.gitmodules')) for n in names) else [n for n in names if n]


def private_grep(j):
    """A Grep by an agent that may not read private files: (its tool input, note); note None: nothing changed. One private file: its masked view is
    searched; a folder: its private files are left out, and named when the call asked for them."""
    ti = j.get('tool_input') or {}
    if private_reader(j):
        return ti, None
    p = _at(ti.get('path') or '.', str(j.get('cwd') or ''))
    if osp.isfile(p) or not osp.isdir(p):
        tier = private_tier(p)
        if not tier:
            return ti, None
        if tier == 'store' or not gc.cache_dir():
            gc.deny(private_why(p, tier))
        return {k: v for k, v in dict(ti, path=masked_copy(p)).items() if k not in ('glob', 'type')}, f'kit guard: {p} holds secrets: its masked view was searched (rule private-file)'
    if private_name(osp.join(p, 'x')) or private_name(osp.join(osp.realpath(p), 'x')):   # ~/.ssh and the like, a link to it
        gc.deny(private_why(p))
    import fnmatch
    rt, left, found, stores = osp.normcase(osp.join(gc.KIT, gc._paths()['runtimeDir'].strip('/\\'))), GREP_NODES, [], secret_paths()
    for d, subs, files in os.walk(p):
        subs[:] = [s for s in subs if s not in ('.git', 'node_modules') and osp.normcase(osp.join(d, s)) != rt]   # what the tool skips too
        left -= len(subs) + len(files)
        if left < 0:
            break
        found += [osp.join(d, n) for n in files if private_name(osp.join(d, n), stores)]
    if left < 0 and (named := _git_files(p)) is not None:
        left, found = 0, [osp.join(p, n) for n in named if private_name(osp.join(p, n), stores)]
    globs = [g for w in str(ti.get('glob') or '').split() for g in (_brace_alts(w) if '{' in w else w.split(',')) if g and g[0] != '!']
    asked = [g for g in globs if private_name(re.sub(r'[*?]+', 'x', g.rsplit('/', 1)[-1]))]
    more = ''
    if left < 0:
        out = [re.sub('[a-z]', lambda m: f'[{m.group(0)}{m.group(0).upper()}]', g) for g in _ANY]   # the tool's globs mind the case
        more = 'kit guard: private-named files (.env*, *.local.*, secrets, keys) are left out of this large tree: name one as path, its masked view is searched (rule private-file)'
    else:
        held = [f for f in found if private_tier(f)]
        out = ['**/' + re.sub(r'[\s,{}\[\]!*]', '?', '/'.join(osp.relpath(f, p).replace('\\', '/').split('/')[-3:])) for f in held]
        hit = [f for f in held if any(fnmatch.fnmatch(osp.basename(f).lower(), g.rsplit('/', 1)[-1].lower()) for g in asked)]
        if hit and private_tier(hit[0]) == 'values' and len(hit) == 1 and len(globs) == len(asked) and gc.cache_dir():
            return {k: v for k, v in dict(ti, path=masked_copy(hit[0])).items() if k not in ('glob', 'type')}, f'kit guard: {hit[0]} holds secrets: its masked view was searched (rule private-file)'
        if hit:
            more = f'kit guard: left out, they hold secrets: {", ".join(hit[:4])}: name one as path, its masked view is searched (rule private-file)'
    if not out:
        return ti, None
    return dict(ti, glob=' '.join([*([str(ti['glob'])] if ti.get('glob') else []), *('!' + g for g in out)])), more

RAW_MD_HOSTS = r'(?:code|docs)\.claude\.com|docs\.anthropic\.com'   # hosts whose .md pages WebFetch passes through whole (usage -Context 12-22); others run the prompt


def fetch_rule(j):
    """A WebFetch of a Markdown or text page (.md, .mdx, .txt) on a host serving raw Markdown comes back whole, its prompt not applied (docs pages: 6-12k tokens,
    usage -Context 12-22): the first ask per url by an agent with Bash is denied with the file route (curl -o, Grep the headings, Read the range); the same ask again passes."""
    url = str((j.get('tool_input') or {}).get('url') or '')
    m = re.match(r'(?i)^https?://(?:' + RAW_MD_HOSTS + r')(?::\d+)?/[^?#\s]*?([^/?#\s]+\.(?:md|mdx|txt))(?:[?#]|$)', url)
    at = str(j.get('agent_type') or '')
    if not m or not j.get('session_id') or not re.fullmatch(r'[\w-]*', at) or not gc.cache_dir():   # no read log: a deny could never turn into a pass
        return
    if at:   # a built-in agent without a kit file, or a kit agent without Bash: nothing cheaper to offer
        try:
            with open(osp.join(gc.KIT, 'agents', f'{at}.md'), encoding='utf-8') as h:
                if not re.search(r'(?m)^tools:.*\bBash\b', h.read(2000)):
                    return
        except OSError:
            return
    who = f"{j['session_id']}-{j.get('agent_id') or 'main'}"
    if seen_lines(who, '.fetch.txt', url, url):
        return
    gc.deny(f'kit guard: {url} is a Markdown / text page: WebFetch returns it whole and ignores your prompt (docs pages 6-12k tokens). Read only the section: '
         f'curl -s {url} -o <dir>/{m.group(1)} (<dir>: crafty.py dir -Agent <your RUN-ID, main in the main session>, written with forward slashes), Grep pattern "^#" -n on that file for its headings, then Read '
         'that heading\'s range (offset / limit). Asking the same WebFetch again passes')
# guard.globIndexSec: one ~1.4 s runtime name index walk per 10 min serves every Glob (review 12-21: a walk per Glob, load-dependent).
# Its gap: files added 5+ levels deep within that age (a folder 3+ deep walks live; _index_stale reads 3 levels).


# ---- index: repos under a folder, the runtime name index, the live walk
def _child_repos(folder):
    """The child folders holding a .git, when folder itself is in no repo (a workspace root); [] inside a repo or unreadable."""
    if gc._in_repo(folder):
        return []
    try:
        with os.scandir(folder) as it:
            return sorted(e.name for e in it if e.is_dir(follow_symlinks=False) and osp.exists(osp.join(e.path, '.git')))
    except OSError:
        return []


def _in_repo(folder):
    up = folder
    while not osp.exists(osp.join(up, '.git')):
        if osp.dirname(up) == up:
            return False
        up = osp.dirname(up)
    return True


def _fold(p):
    return p.lower() if os.name == 'nt' else p   # Windows paths match in any case


def _brace_alts(s):
    m = re.search(r'\{([^{}]*)\}', s)
    return [y for a in m.group(1).split(',') for y in _brace_alts(s[:m.start()] + a + s[m.end():])] if m else [s]


def _index_stale(rt, rel):
    """A folder on the Glob's path, or below it to 3 levels deep in the tree, changed after the index was written: files it has not seen."""
    try:
        t = osp.getmtime(osp.join(gc.cache_dir() or '?', 'glob-index.json')) + 1   # +1: its own write in cache/
        parts = [p for p in rel.split('/') if p]
        if any(osp.getmtime(osp.join(rt, *parts[:i])) > t for i in range(len(parts) + 1)):
            return True
        todo = [(osp.join(rt, *parts), len(parts))]   # the folders below it, to 3 deep in the tree (the index keys): new files there
        while todo:
            d, depth = todo.pop()
            with os.scandir(d) as it:
                for e in it:
                    if depth < 3 and e.is_dir(follow_symlinks=False):
                        if e.stat().st_mtime > t:
                            return True
                        todo.append((e.path, depth + 1))
        return False
    except OSError:
        return False   # no index yet: _runtime_index builds it


def _read_index(f):
    """(index, bytes read, room) of the name index: line 1 = the whole index, each later line = {folder: {name: its count now, 0 = gone}}. room: the
    bytes of changes it still takes before the next write is whole (half of line 1). A damaged file: (None, its bytes, 0)."""
    raw = b''
    try:
        with open(f, 'rb') as h:
            raw = h.read()
        head, *rest = raw.splitlines()
        idx = json.loads(head)
        for ln in rest:
            for k, names in json.loads(ln).items():
                d = idx.setdefault(k, {})
                d.update(names)
                for n in [n for n, c in names.items() if not c]:
                    del d[n]
        return idx, len(raw), len(head) + len(head) // 2 - len(raw)
    except (OSError, ValueError, AttributeError):
        return None, len(raw), 0


def _write_index(f, old, idx, room):
    """Add the changed names as one line (a rebuild changes a few of 500k), or write the whole index when they do not fit in room."""
    diff = {}
    for k in idx.keys() | old.keys():
        a, b = old.get(k, {}), idx.get(k, {})
        if a != b:
            diff[k] = {**{n: 0 for n in a if n not in b}, **{n: c for n, c in b.items() if a.get(n) != c}}
    add = json.dumps(diff, separators=(',', ':')).encode() + b'\n'
    if len(add) <= room:
        if diff:
            with open(f, 'r+b') as h:   # never creates it: a change line is no index
                h.seek(0, 2)
                h.write(add)
        os.utime(f)   # the index is as new as this walk
        return
    with open(f'{f}.{os.getpid()}.tmp', 'w', encoding='utf-8', newline='\n') as h:
        h.write(json.dumps(idx, separators=(',', ':')) + '\n')
    os.replace(f'{f}.{os.getpid()}.tmp', f)


def _runtime_index(rt, fresh=False):
    """{first three runtime folders ('.' = its top files; Windows: lowercase): {lowercase file name: count}}, rebuilt when older than
    guard.globIndexSec or fresh (a folder on the Glob's path changed), one process at a time (lock); None: another process rebuilds it
    and the old one is stale or missing (the caller walks live)."""
    cache = gc.cache_dir()
    if not cache:
        return None   # no cache folder: the caller walks live
    f = osp.join(cache, 'glob-index.json')
    old, size, room = _read_index(f)
    try:
        if old is not None and time.time() - osp.getmtime(f) < gc.param('guard.globIndexSec') and not fresh:
            return old
    except OSError:
        pass
    lock = f + '.lock'
    try:
        if osp.isfile(lock) and time.time() - osp.getmtime(lock) > 30:
            os.remove(lock)   # a rebuild that died
        os.makedirs(osp.dirname(f), exist_ok=True)
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        return None   # another process rebuilds it; the old one is stale: never a bound
    try:
        if not osp.isfile(f) or osp.getsize(f) != size:   # written since the read: the changes are against what is there now
            old, size, room = _read_index(f)
        idx = {}
        from _kit import os_
        for root, _, files in os_.walk(rt):
            d = idx.setdefault(_fold('/'.join(osp.relpath(root, rt).replace('\\', '/').split('/')[:3])), {})
            for n in files:
                d[n.lower()] = d.get(n.lower(), 0) + 1
        _write_index(f, old or {}, idx, room)
        return idx
    except OSError:
        return None
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _index_bound(idx, rel, tail):
    """Counter(index key: files whose name matches tail's last part) under rel ('': the whole tree, else at most 2 deep): >= the real hits."""
    import fnmatch
    from collections import Counter
    rx = re.compile('|'.join(fnmatch.translate(a.split('/')[-1].lower()) for a in set(_brace_alts(tail))))
    out = Counter()
    for k, names in idx.items():
        if not rel or k == rel or k.startswith(rel + '/'):
            n = sum(c for name, c in names.items() if rx.match(name))
            if n:
                out[k] = n
    return out


def _runtime_hits(folder, tail, base, secs=1.5):   # the live runtime tree (220k files) walks in ~1.3 s
    """Counter(first folder under base: files under base that Glob tail from folder matches), up to guard.globMaxHits within secs;
    None: out of time or no translate (no guess)."""
    import glob
    from collections import Counter
    if not hasattr(glob, 'translate'):
        return None
    rx = [re.compile(glob.translate(a, recursive=True, include_hidden=True), re.I if os.name == 'nt' else 0) for a in set(_brace_alts(tail))]
    deep, hits, t0, cap = '**' in tail, Counter(), time.monotonic(), glob_max_hits()
    for root, dirs, files in os.walk(base):
        if time.monotonic() - t0 > secs:
            return None
        rel = osp.relpath(root, folder).replace('\\', '/')
        rel = '' if rel == '.' else rel + '/'
        if not deep and rel.count('/') >= tail.count('/'):
            dirs[:] = []
        for f in files:
            if any(r.match(rel + f) for r in rx):
                hits[osp.relpath(root, base).replace('\\', '/').split('/')[0]] += 1
                if sum(hits.values()) >= cap:
                    return hits
    return hits
