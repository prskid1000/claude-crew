"""guard_context.py: guard_client.py's context rules (Read and its images, Grep; owner 2026-11-22: big whole-file Reads
filled agents' context). guard_client.context() runs this file in a module bound to the running client as `gc`: its
state (HOOK, KIT, REWRITE) and the names tests patch (param, deny, cache_dir, _in_repo) stay one copy, never a second import.
Usage: none (guard_client.py loads it; guard_client.<name> resolves its names). Exit codes: none (library).
Sections: L13-307 read · L310-389 search · L392-415 repos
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


def image_rule(f):
    """A screenshot costs ~2k tokens per read: its browser.viewScale copy when there is one."""
    view = osp.join(gc.cache_dir() or '?', 'shot-view', hashlib.sha1(osp.abspath(f).lower().encode('utf-8')).hexdigest()[:10] + '-' + re.sub(r'\.\w+$', '', re.sub(r'^.*[\\/]', '', f)) + '.jpg')   # ui_checks view_copy: same key
    try:
        if osp.abspath(f).lower() == view.lower() or os.stat(view).st_mtime < os.stat(f).st_mtime - 5:
            return None
    except OSError:
        return None
    gc.REWRITE['file_path'] = view   # runs as the smaller copy: a deny cost 51 retries in 2 h (bossy audit 2026-12-14)
    return f'kit guard: ran as the smaller copy {view} (browser.viewScale, ~40% fewer image tokens); the full image (small text): the same Read with limit: 1'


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
    if 'git did not answer in time' in f:
        return 'kit guard: git did not answer in time (too slow) to check this call for private files (rule private-file): send it again, or name a folder in it. Nothing was found.'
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
    """Cap a Read at the read limits (bypass mode: its range rewritten, the way on told); never a deny."""
    f = str(ti.get('file_path') or '')
    if f and ti.get('limit') is None and re.search(r'(?i)\.(png|jpe?g|webp)$', f):
        return image_rule(f)
    if not f or ti.get('pages') or re.search(r'(?i)\.(png|jpe?g|gif|webp|bmp|ico|svg|pdf|ipynb)$', f):
        return None
    max_l, max_kb, max_t = gc.param('guard.readMaxLines'), gc.param('guard.readMaxKB'), gc.param('usage.context.bigResultTokens')
    bpt = 3 if f.lower().endswith('.json') else 4   # JSON tokenizes at ~3 bytes a token (a 22 KB spec.json Read cost 8.3k tokens)
    cap_b = min(max_t * bpt if max_t else 1e12, max_kb * 1024 if max_kb else 1e12)
    try:
        frm = max(1, int(float(ti.get('offset') or 1)))
        upto = frm + (int(float(ti.get('limit') or 0)) if ti.get('limit') is not None else 2000)   # no limit: the Read tool's 2000 lines
    except (TypeError, ValueError):
        frm, upto = 1, 2001
    rf, name = osp.abspath(f), osp.basename(f)
    whole = ti.get('limit') is None and frm <= 1   # offset 1 with no limit reads it all
    try:
        size = os.stat(f).st_size
        if not osp.isfile(f):
            return None
        lines, nbytes, fit, big = _scan_range(f, size, frm, upto, int(cap_b))
    except OSError:
        return None
    if gc.bypass() and not private_name(f) and not private_name(osp.realpath(f)):
        tok = int(((size if whole else nbytes) + 8 * lines) / bpt + 0.5)   # lib/usage.py's sizing: text + a line-number prefix per line, / bytes per token
        log_t = gc.param('usage.context.logTokens')   # a whole build / test log: the failure sits at the end
        if whole and log_t and tok > log_t and re.search(r'(?i)\.(log|out)$|(?<![a-z0-9])(?:build|tests?)(?:[-_](?:log|output|out|results?|full|last))+\.txt$|[\\/](?:build|test)\.txt$|[\\/](check-logs|kit-tests-fail)[\\/]', f):
            with open(f, 'rb') as h:   # the whole file's lines: a range scan stops early
                total = sum(b.count(b'\n') for b in iter(lambda: h.read(1 << 20), b''))
            gc.REWRITE.update(offset=max(1, total - 119), limit=120)
            return (f'kit guard: the end shown (from line {max(1, total - 119)}) of {name}, a log of ~{tok} tokens: Grep it for fail|error|exception|traceback|not ok|ERR! '
                    '(output_mode content, -i, -n, -C 3), or Read another part with offset and limit')
        # a kit script is run, not read (owner 2026-11-26): the live kit's only (a kit worktree's copy is kitty's and revy's work)
        if whole and 0 < gc.param('guard.kitScriptLines') < lines and rf.lower().startswith(gc.KIT.lower() + os.sep) \
                and re.match(r'(?i)^(skills|kitlib|workflows|scripts)[\\/](?!.*node_modules[\\/]).*\.(ps1|py|m?js)$', rf[len(gc.KIT) + 1:]):
            gc.REWRITE['limit'] = 40
            return f'kit guard: a kit script ({lines} lines) is run, not read whole: its top 40 lines shown (usage, verbs, Sections: map); then Read only the section you need'
        if (max_l and lines > max_l) or (max_kb and nbytes > max_kb * 1024) or (max_t and tok > max_t):
            fit = int(min(max_l or 1e9, cap_b // (nbytes / lines + 8) if fit is None else fit)) if lines and nbytes else 0
            if fit and whole and (o := outline(f)) and o[0] < fit:
                gc.REWRITE['limit'] = o[0]
                return (f'kit guard: lines 1-{o[0]} shown of {name} (whole: ~{tok} tokens). The rest, name first..last line: {o[1]}. '
                        'Read the ranges you need (offset / limit), several in one message')
            tree = f' (its tree: kitbag.py shape {f})' if f.lower().endswith('.json') else ''
            if fit:
                gc.REWRITE['limit'] = fit
                return (f'kit guard: lines {frm}-{frm + fit - 1} shown (the cap; you asked for ~{tok} tokens): '
                        f'go on with Read offset {frm + fit} limit {fit}, only if you need it{tree}')
            return f'kit guard: line {big or frm} alone is over the cap: Grep -o a pattern on it is smaller{tree}'
    watch = gc.param('usage.context.rereadWatch')
    if ti.get('limit') is not None or not who or not watch:
        return None
    key = rf.lower() + (f'@{frm}' if frm > 1 else '')   # an open-ended Read counts per offset (checky polled task .output files with offset 1, supervise 2026-12-09)
    n = len(seen_lines(who, '.whole.txt', key, f'{key}\t{lines}')) + 1
    if n >= max(3, watch):
        return (f'kit guard: whole Read {n} of {name} by you ({lines} lines now): a growing log: next time Read offset {frm + lines}; '
                'else note its facts (crafty.py checkpoint -Notes), then ranges')
    if whole and lines > 40:
        with open(f, 'rb') as h:
            top = b''.join(h.readline() for _ in range(40))
        if re.search(rb'(?m)^(?:#|//)?\s*Sections: L\d+(?:-\d+)? ', top):
            return f'kit guard: {name} has a Sections: map in its top lines: next time Read only the section you need'
    return None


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


# ---- search: the Grep line cap, private files left out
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
        '*{secret,credential}*.{json,yml,yaml,properties,txt,env,ini,conf,cfg,toml,csv}', '**/.aws/**', '**/.kube/**', '**/.docker/**', '**/.ssh/**', '**/.gnupg/**', 'environ', '*secret', '*secrets', '*credential']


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
        out = [re.sub('[a-z]', lambda m: f'[{m.group(0)}{m.group(0).upper()}]', g) for g in _ANY + [s.rsplit('/', 1)[-1] for s in stores]]   # the tool's globs mind the case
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


# ---- repos: the repos under a folder, brace patterns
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


def _brace_alts(s):
    m = re.search(r'\{([^{}]*)\}', s)
    return [y for a in m.group(1).split(',') for y in _brace_alts(s[:m.start()] + a + s[m.end():])] if m else [s]
