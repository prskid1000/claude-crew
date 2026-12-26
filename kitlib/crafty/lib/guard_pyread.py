"""Guard script-faults, python reads: python -c reads of one JSON file run on the real document; python -c imports and literal file
reads; a work/ script opening a relative argv path after os.chdir (moved from guard_scripts.py; guard_scripts re-exports the names).
Usage: imported by crafty.lib.guard_scripts (no CLI). Exit codes: none (library).
Sections: L12-1340 json walk"""
import difflib, fnmatch, glob, json, os, re, time

from _kit import paths
from crafty.lib.guard import drive_path, is_rooted
from crafty.lib.guard_shell import JSON_WALK_MAX_BYTES, _join_path, _leaf_name, _ls, _split_path, _ulen, json_keys, json_shape, shell_var


# ---- json walk: python -c reads of one JSON file run on the real document; python -c imports and literal file reads
class _JsonMiss(Exception):
    """The first read the real document refuses: (ast node, why)."""


class _JsonFlow(Exception):
    """break / continue / the end of what the walk can know: (kind,)."""


_J_UNK = type('unknown', (), {'__repr__': lambda s: '?'})()
_J_FULL = {'list', 'tuple', 'set', 'frozenset', 'dict', 'sorted', 'sum', 'max', 'min', 'Counter', 'join'}   # they read every item of a generator
_J_CHANGE = {'append', 'extend', 'insert', 'update', 'setdefault', 'pop', 'popitem', 'remove', 'clear', 'sort', 'reverse'}
_J_PURE = _J_FULL | {'print', 'len', 'str', 'repr', 'type', 'isinstance', 'enumerate', 'zip', 'reversed', 'any', 'all', 'next', 'range', 'int', 'float',
                     'bool', 'map', 'filter', 'round', 'abs', 'iter', 'json', 'collections', 'itertools', 'pprint', 're', 'os', 'sys', 'math'}   # never change an argument


def _json_say(v):
    return 'null' if v is None else f'an object (keys: {", ".join(map(str, list(v)[:12])) or "none"})' if isinstance(v, dict) else \
        f'a list of {len(v)}' if isinstance(v, (list, tuple)) else \
        f"the string {v[:40]!r}{' (JSON text: json.loads it first)' if v.lstrip()[:1] in ('{', '[') else ''}" if isinstance(v, str) else f'the {type(v).__name__} {v!r}'


def py_json_walk(code, doc, cap=400, budget=60000, src=None):
    """Run the code's reads of its one json.load document on the real data: ['k'] / [n] / .get / .items / attributes, for loops,
    comprehensions and the if tests the data decides -> (line, expression, why) of the first read Python would refuse, else None.
    Anything it cannot know (another source, a call, a store into the data) is left alone: no guess (faults 2026-12-07)."""
    import ast
    tree = ast.parse(code)
    for i, st in enumerate(tree.body):   # from the first statement that changes the data or handles its own misses: not walked (the reads before it run on the file as read; faults 2026-12-21 d['pages'] += after the miss)
        if any((isinstance(n, (ast.Subscript, ast.Attribute)) and not isinstance(n.ctx, ast.Load)) or isinstance(n, (ast.Try, ast.Global, ast.Nonlocal))
               or (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _J_CHANGE) for n in ast.walk(st)):
            del tree.body[i:]
            break
    for n in ast.walk(tree):   # for x in sorted(v, key=...): every item of v is visited, so walk v (faults 2026-12-25: x['unused']); a break would depend on the order
        if isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and getattr(n.iter.func, 'id', '') == 'sorted' and len(n.iter.args) == 1 \
                and not any(isinstance(b, (ast.Break, ast.Return, ast.Raise)) or (isinstance(b, ast.Name) and isinstance(b.ctx, ast.Store))   # order-dependent
                            or (isinstance(b, ast.Call) and getattr(b.func, 'attr', getattr(b.func, 'id', '')) in ('exit', 'quit', '_exit')) for s in n.body for b in ast.walk(s)):
            n.iter = n.iter.args[0]
            n.orelse.append(ast.copy_location(ast.Assign(targets=[n.target], value=ast.Constant(value=None)), n))   # the last item differs: unknown after
    env, left = {}, [budget]

    def stored(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                env[n.id] = _J_UNK
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                env[n.name] = _J_UNK

    def bind(target, v):
        if isinstance(target, ast.Name):
            env[target.id] = v
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(v, (tuple, list)) and len(v) == len(target.elts) \
                and not any(isinstance(e, ast.Starred) for e in target.elts):
            for e, x in zip(target.elts, v):
                bind(e, x)
        else:
            stored(target)

    def items(node, v):
        if isinstance(v, (list, tuple)):
            return list(v)
        if isinstance(v, dict):
            return list(v)
        if v is None or isinstance(v, (bool, int, float)):
            raise _JsonMiss(node, f'it is {_json_say(v)}: a loop cannot walk it')
        if isinstance(v, str) and v:   # its first character stands for all: .get on one fails on each (faults 2026-12-10: a body kept as JSON text)
            return [v[0]]
        return None   # unknown

    def comp(node, elts, lazy=False, first=False, until=''):
        out, known, outer = [], [True], dict(env)

        def done():   # next(): its first item; any() / all(): the first item that decides it (or one it cannot know)
            return (first and (out or not known[0])) or (until and (not known[0] or (out and (out[-1] is _J_UNK or bool(out[-1]) == (until == 'any')))))

        def level(i):
            if i == len(node.generators):
                out.append(tuple(ev(e) for e in elts) if len(elts) > 1 else ev(elts[0]))
                return
            g = node.generators[i]
            gv = ev(g.iter)
            seq = items(g.iter, gv)
            known[0] = known[0] and not isinstance(gv, str)   # one character walked, not the whole text: no value
            if seq is None or len(seq) > cap:
                known[0] = False
                stored(g.target)
                return
            for x in seq:
                bind(g.target, x)
                for c in g.ifs:
                    t = ev(c)
                    if t is _J_UNK or not t:
                        known[0] = known[0] and t is not _J_UNK
                        break
                else:
                    level(i + 1)
                if done():   # next(<generator>), any(), all(): they stop early
                    return
                if lazy:   # a generator its caller may stop early: only its first item is sure to be read
                    known[0] = False
                    return
        try:
            level(0)
        finally:   # its loop names are its own
            env.clear()
            env.update(outer)
        if first:
            return out[:1] if known[0] else _J_UNK   # [] = known empty
        return out if known[0] and not any(x is _J_UNK for x in out) else _J_UNK
    full = set()   # generators handed whole to a caller that reads every item

    def ev(n):
        left[0] -= 1
        if left[0] < 0:
            raise _JsonFlow('end')
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            return env.get(n.id, _J_UNK)
        if isinstance(n, ast.Subscript):
            v = ev(n.value)
            if isinstance(n.slice, ast.Slice):
                lo, hi, st = (ev(x) if x is not None else None for x in (n.slice.lower, n.slice.upper, n.slice.step))
                if isinstance(v, (list, tuple, str)) and all(x is None or (isinstance(x, int) and not isinstance(x, bool)) for x in (lo, hi, st)) and st != 0:
                    return v[lo:hi:st]
                if v is None or isinstance(v, (dict, bool, int, float)):
                    raise _JsonMiss(n, f'it is {_json_say(v)}: it has no slice')
                return _J_UNK
            k = ev(n.slice)
            if v is _J_UNK or k is _J_UNK:
                return _J_UNK
            if isinstance(v, dict):
                if isinstance(k, (str, int, float, bool, type(None))):
                    if k in v:
                        return v[k]
                    raise _JsonMiss(n, f'no key {k!r}: it is {_json_say(v)}')
                return _J_UNK
            if isinstance(v, (list, tuple, str)):
                if isinstance(k, int) and not isinstance(k, bool):
                    if -len(v) <= k < len(v):
                        return v[k]
                    raise _JsonMiss(n, f'no item {k}: it is {_json_say(v)}')
                if isinstance(k, str):
                    raise _JsonMiss(n, f'it is {_json_say(v)}, not an object: no key {k!r}')
                return _J_UNK
            if v is None or isinstance(v, (bool, int, float)):
                raise _JsonMiss(n, f'it is {_json_say(v)}: it has no [{k!r}]')
            return _J_UNK
        if isinstance(n, ast.Attribute):
            v = ev(n.value)
            if v is not _J_UNK and not hasattr(v, n.attr):
                raise _JsonMiss(n, f'it is {_json_say(v)}: it has no .{n.attr}')
            return _J_UNK
        if isinstance(n, ast.Call):
            f, kws = n.func, {k.arg: k.value for k in n.keywords}
            if isinstance(f, ast.Attribute) and f.attr in ('load', 'loads') and isinstance(f.value, ast.Name) and f.value.id == 'json':
                if set(kws) - {'encoding'}:
                    return _J_UNK   # a hook or decoder class makes other values
                sv = ev(n.args[0]) if f.attr == 'loads' and len(n.args) == 1 else _J_UNK
                if isinstance(sv, str):   # a text value of the document (a saved body): parsed as Python would (faults 2026-12-10: Extra data, a cut body)
                    try:
                        return json.loads(sv)
                    except ValueError as e:
                        raise _JsonMiss(n, f'json.loads fails on its text of {len(sv)} chars ({str(e).splitlines()[0]}), starting {sv[:40]!r}') from None
                if sv is not _J_UNK or (src and f.attr == 'loads' and not (lambda a0: isinstance(a0, ast.Name) and a0.id == src)(n.args[0].value if n.args and isinstance(n.args[0], ast.Subscript) else n.args[0] if n.args else None)):
                    return _J_UNK   # a dict / list given, or text not read from the file: not the document (faults 2026-12-14: r = json.loads(r) if isinstance(r, str) else r)
                return doc
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
            if name in ('exit', 'quit', '_exit'):
                raise _JsonFlow('end')
            builtin = isinstance(f, ast.Name) and f.id not in env
            if builtin and name == 'isinstance' and len(n.args) == 2 and not kws:
                kinds = {'dict': dict, 'list': list, 'str': str, 'int': int, 'float': float, 'bool': bool, 'tuple': tuple}
                v, want = ev(n.args[0]), n.args[1].elts if isinstance(n.args[1], ast.Tuple) else [n.args[1]]
                if v is not _J_UNK and all(isinstance(w, ast.Name) and w.id in kinds and w.id not in env for w in want):
                    return isinstance(v, tuple(kinds[w.id] for w in want))
                return _J_UNK
            if builtin and name == 'next' and 1 <= len(n.args) <= 2 and isinstance(n.args[0], ast.GeneratorExp) and not kws:   # faults 2026-12-21: next(v for v in d.values() if ...)
                r = comp(n.args[0], [n.args[0].elt], first=True)
                if len(n.args) == 2:   # its default is read before next() runs
                    ev(n.args[1])
                elif r == []:
                    raise _JsonMiss(n, 'no item passes its filters: next() raises StopIteration (give it a default)')
                return r[0] if r and r is not _J_UNK else _J_UNK
            if builtin and name in ('any', 'all') and len(n.args) == 1 and isinstance(n.args[0], ast.GeneratorExp) and not kws:   # faults 2026-12-21: if any(x in fl for x in (...)) gated f['line']
                r = comp(n.args[0], [n.args[0].elt], until=name)
                return r if r is _J_UNK else (any if name == 'any' else all)(r)
            recv, root = _J_UNK, f
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(f, ast.Attribute):
                recv = ev(f.value)
                if recv is not _J_UNK and not hasattr(recv, f.attr):
                    raise _JsonMiss(n, f'it is {_json_say(recv)}: it has no .{f.attr}()')
            elif not isinstance(f, ast.Name):
                ev(f)
            if len(n.args) == 1 and isinstance(n.args[0], ast.GeneratorExp) and name in _J_FULL and (builtin or isinstance(f, ast.Attribute)):
                full.add(id(n.args[0]))
            args = [ev(a.value if isinstance(a, ast.Starred) else a) for a in n.args]
            for x in kws.values():
                ev(x)
            pure = recv is not _J_UNK or (isinstance(root, ast.Name) and root.id in _J_PURE and root.id not in env)
            if not pure and any(isinstance(a, (dict, list)) for a in args):
                raise _JsonFlow('end')   # an unknown function may change the data it gets
            if any(isinstance(a, ast.Starred) for a in n.args) or kws or any(a is _J_UNK for a in args):
                return _J_UNK
            if isinstance(recv, dict) and isinstance(f, ast.Attribute):
                if f.attr == 'get' and 1 <= len(args) <= 2 and isinstance(args[0], (str, int, float, bool, type(None))):
                    return recv.get(*args)
                if f.attr in ('items', 'values', 'keys') and not args:
                    return [tuple(x) for x in recv.items()] if f.attr == 'items' else list(getattr(recv, f.attr)())
            elif builtin and len(args) == 1 and isinstance(args[0], (dict, list, tuple)):
                v = args[0]
                if name in ('len', 'list', 'tuple', 'reversed', 'enumerate'):
                    return len(v) if name == 'len' else list(enumerate(v)) if name == 'enumerate' else list(v)[::-1] if name == 'reversed' else list(v)
            return _J_UNK
        if isinstance(n, ast.BoolOp):
            v = _J_UNK
            for x in n.values:
                v = ev(x)
                if v is _J_UNK or bool(v) == isinstance(n.op, ast.Or):
                    return v
            return v
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.USub) and isinstance(v, (int, float)) and not isinstance(v, bool):
                return -v
            return (not v) if isinstance(n.op, ast.Not) and v is not _J_UNK else _J_UNK
        if isinstance(n, ast.Compare):
            a, b = ev(n.left), ev(n.comparators[0])
            if len(n.ops) > 1 or a is _J_UNK or b is _J_UNK:
                return _J_UNK
            op = n.ops[0]
            try:
                return ((a in b) != isinstance(op, ast.NotIn) if isinstance(op, (ast.In, ast.NotIn)) else
                        (a == b) != isinstance(op, ast.NotEq) if isinstance(op, (ast.Eq, ast.NotEq)) else
                        (a is b) != isinstance(op, ast.IsNot) if isinstance(op, (ast.Is, ast.IsNot)) and b is None else _J_UNK)
            except TypeError:
                return _J_UNK
        if isinstance(n, ast.IfExp):
            t = ev(n.test)
            if t is _J_UNK:   # json.loads(t[t.index('{'):]) if ... else json.loads(t): either branch is the document (faults 2026-12-08)
                b = [ev(x) for x in (n.body, n.orelse) if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr in ('load', 'loads')]
                return doc if len(b) == 2 and all(x is doc for x in b) else _J_UNK
            return ev(n.body if t else n.orelse)
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return comp(n, [n.elt], isinstance(n, ast.GeneratorExp) and id(n) not in full)
        if isinstance(n, ast.DictComp):
            comp(n, [n.key, n.value])
            return _J_UNK
        if isinstance(n, ast.NamedExpr):
            v = ev(n.value)
            bind(n.target, v)
            return v
        if isinstance(n, (ast.List, ast.Tuple)):
            vs = [ev(e.value if isinstance(e, ast.Starred) else e) for e in n.elts]
            if any(v is _J_UNK for v in vs) or any(isinstance(e, ast.Starred) for e in n.elts):
                return _J_UNK
            return vs if isinstance(n, ast.List) else tuple(vs)
        if isinstance(n, ast.Dict):
            ks, vs = [ev(k) if k is not None else _J_UNK for k in n.keys], [ev(v) for v in n.values]
            ok = all(isinstance(k, (str, int, float, bool)) for k in ks) and not any(v is _J_UNK for v in vs)
            return dict(zip(ks, vs)) if ok else _J_UNK
        if isinstance(n, ast.Lambda):
            return _J_UNK
        for c in ast.iter_child_nodes(n):   # f-strings, arithmetic, sets, starred: their parts are read, the value is not known
            if isinstance(c, ast.expr):
                ev(c)
        return _J_UNK

    def breaks(node, stop=False):
        return any(isinstance(x, (ast.Break, ast.Return, ast.Raise) if stop else (ast.Break, ast.Continue, ast.Return, ast.Raise)) or
                   (isinstance(x, ast.Call) and (getattr(x.func, 'attr', '') or getattr(x.func, 'id', '')) in ('exit', 'quit', '_exit')) for x in ast.walk(node))

    def run(body):
        for s in body:
            if isinstance(s, ast.Expr):
                ev(s.value)
            elif isinstance(s, ast.Assign):
                v = ev(s.value)
                for t in s.targets:
                    bind(t, v)
            elif isinstance(s, (ast.AugAssign, ast.AnnAssign)):
                if s.value is not None:
                    ev(s.value)
                stored(s.target)
            elif isinstance(s, ast.If):
                t = ev(s.test)
                if t is _J_UNK:
                    stored(s)
                    if breaks(s):   # an undecided break or exit may stop the loop: later items stay unread
                        raise _JsonFlow('end' if breaks(s, stop=True) else 'continue')
                else:
                    run(s.body if t else s.orelse)
            elif isinstance(s, ast.For):
                sv = ev(s.iter)
                seq = items(s.iter, sv)
                if seq is None or len(seq) > cap:
                    stored(s)
                    continue
                for x in seq:
                    bind(s.target, x)
                    try:
                        run(s.body)
                    except _JsonFlow as e:
                        if e.args[0] == 'break':
                            break
                        if e.args[0] == 'end':
                            raise
                stored(ast.Module(body=s.orelse, type_ignores=[]))
                if isinstance(sv, str):
                    stored(s)   # one character stood for all: what the body set is unknown after it
            elif isinstance(s, (ast.Break, ast.Continue)):
                raise _JsonFlow('break' if isinstance(s, ast.Break) else 'continue')
            elif isinstance(s, (ast.Import, ast.ImportFrom)):
                for a in s.names:
                    if not (isinstance(s, ast.Import) and not a.asname and a.name in _J_PURE):   # import json: the module stays pure (json.dump(r, f) kept the walk: faults 2026-12-14)
                        env[(a.asname or a.name).split('.')[0]] = _J_UNK
            elif isinstance(s, ast.Assert):
                t = ev(s.test)
                if t is _J_UNK or not t:
                    raise _JsonFlow('end')
            elif isinstance(s, (ast.Return, ast.Raise)):
                raise _JsonFlow('end')
            elif isinstance(s, ast.Pass):
                pass
            else:   # def, class, while, with, match: what they store is unknown from here on
                stored(s)
                if isinstance(s, (ast.While, ast.With, ast.Match)) and breaks(s):
                    raise _JsonFlow('end')
    try:
        run(tree.body)
    except _JsonFlow:
        return None
    except _JsonMiss as e:
        node, why = e.args
        return node.lineno, (ast.get_source_segment(code, node) or '')[:80], why
    return None


# python -c code that opens a literal file (faults 2026-12-03, path-missing / data-shape: agents guess file names and keys)
_PY_OPEN = re.compile(r'\bopen\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\1(?=\s*[,)])(?P<rest>[^)]*)\)')   # , or ) after the name: 'open(' in l or 'x(' in l is no call
_PY_WOPEN = re.compile(r'''\bopen\((?:[^()]|\([^()]*\))*?,\s*(?:mode\s*=\s*)?['"][^'"]*[wax][^'"]*['"]''')   # open(p, 'w' / 'a' / 'x'): a file the code writes
_RO_SEG = re.compile(r'(?m)(?:^|(?<=[;&|]))\s*(?:grep|egrep|rg|ls|cat|head|tail|wc|stat|git\s+(?:-C\s+\S+\s+)?(?:ls-files|log|show|diff|grep|status))\b(?![^;&|\n>]*--output\b)[^;&|\n>]*(?=[;&\n]|\|(?!\s*(?:xargs|while)\b)|$)')   # a shell step that only reads (no > / --output write, no | xargs / while after it)


def _named_twice(raw, leaf, code=''):
    """leaf is named twice outside read-only shell steps (an earlier step may write it; nm.zip, a.json.gz too), as a whole path part: no nm in
    tmp1inm6 or nm-old. code: the python -c text, counted as typed."""
    part = re.compile(r'(?<![\w.-])(?:-[A-Za-z]{1,6})?' + re.escape(leaf) + r'(?![\w-])')   # curl -sodata.json: a flag's own value
    at = raw.find(code[:40]) if code else -1
    if code and at < 0:
        return len(part.findall(raw)) > 1   # code not found as typed: no split
    shell = raw[:at] + raw[at + len(code):] if code else raw
    return len(part.findall(_RO_SEG.sub('', shell)) + part.findall(code)) > 1


def _tests_dir(raw, d, cwd=''):
    """raw holds its own test -d / [ -d ] of folder d (a leading $VAR is read as its value, whole path parts compared); a loop var's test of other folders is no guard."""
    parts = d.rstrip('/').lower().split('/')
    for t in re.findall(r'(?:^|[\s;&|(!])(?:test|\[\[?)\s+(?:!\s+)?-[de]\s+("[^"\n]*"|\'[^\'\n]*\'|[^\s;&|)]+)', raw):
        t = re.sub(r'^\$\{?(\w+)\}?(?=/|$)', lambda m: shell_var('$' + m.group(1), raw) or m.group(0), t.strip('"\''))
        t = t.replace('\\', '/').rstrip('/')
        t = drive_path(t)
        at = t if not cwd or re.match(r'^([A-Za-z]:|/)', t) else _join_path(cwd, t)
        tp = t.lower().split('/')
        if parts[-1] in tp or (tp[-1] in parts and not os.path.isdir(at)):
            return True
    return False
_PY_JL = re.compile(r'\bjson\.load\(\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\1')
_PY_JT = re.compile(r'\b(?P<v>\w+)\s*=\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n{}$*?%]+)\2[^)]*\)\.read\(\)(?:\.strip\(\))?(?=\s*(?:[;\n]|$))')   # a file read as text and kept whole, json.loads'd below
_PY_TEXT = re.compile(r'\b(?P<v>\w+)\s*=\s*open\(\s*r?([\'"])[^\'"\r\n]+\2[^)]*\)\.read\(\)')


def _py_text_reads(code):
    """Names a literal file is read into as text and never parsed (t = open('doc.md').read(); print(t[:99])): a second file, no JSON source."""
    return [m.group('v') for m in _PY_TEXT.finditer(code) if not re.search(rf"\bjson\.loads?\([^)\n]*\b{re.escape(m.group('v'))}\b", code)]


_PY_WANT = re.compile(r'(?<=[\w)\]])\[\s*(?P<q1>[\'"])(?P<k1>[^\'"\r\n]{1,80})(?P=q1)\s*\]|\.get\(\s*(?P<q2>[\'"])(?P<k2>[^\'"\r\n]{1,80})(?P=q2)')
_PY_IMP = re.compile(r'(?:^|;)\s*(?:from\s+(?P<f>[\w.]+)\s+import\b|import\s+(?P<i>[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*))', re.M)
_PY_IMPMOD = re.compile(r'\bimportlib\.import_module\(\s*r?[\'"]([\w.]+)[\'"]\s*\)')
_PY_SPECFILE = re.compile(r'\bspec_from_file_location\(\s*r?[\'"][\w.]+[\'"]\s*,\s*r?([\'"])(?P<f>[^\'"\r\n]+\.py)\1\s*\)')   # a module loaded by file path
_PY_SPECLOAD = re.compile(r'\bimportlib\.util\b(?:\s+as\s+\w+)?|\bfrom\s+importlib(?:\.util)?\s+import\s+[\w ,]+|(?:\b[\w.]+\.)?\b(?:spec_from_file_location|module_from_spec)\(|\.loader\.exec_module\(')
_PY_TOPIMP = re.compile(r'(?m)^(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))')   # a module's own top-level imports (column 0)
_PY_SETPATH = re.compile(r'(?m)^[ \t]*sys\.path(?:\.insert|\.append|\[[^\]]*\]\s*=)')
_PY_SYSPATH = re.compile(r'sys\.path\.(?P<op>insert)\(\s*0\s*,\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]*)(?P=q)\s*\)|sys\.path\.(?P<op2>append)\(\s*r?(?P<q2>[\'"])(?P<p2>[^\'"\r\n]*)(?P=q2)\s*\)'
                         r'|sys\.path\[\s*:\s*0\s*\]\s*=\s*\[(?P<l>(?:\s*r?[\'"][^\'"\r\n]*[\'"](?:(?:\s*,)?\s*r?[\'"][^\'"\r\n]*[\'"])*\s*,?)?)\]')
_PY_LOADED_PART = r'\s*=\s*json\.loads?\((?:[^()\n]|\([^()\n]*(?:\([^()\n]*\)[^()\n]*)?\))*\)\s*\['   # d = json.load(...)['response']
_PY_GLOB = re.compile(r'(?:^|[;\n])\s*(?P<v>\w+)\s*=\s*(?P<e>[^;\n]*?\bglob\.glob\(\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]+)(?P=q)\s*\)[^;\n]*)')
_PY_GLOB_PICK = re.compile(r'(?P<s>sorted\(\s*)?glob\.glob\([^)]*\)(?(s)\s*\))\s*\[\s*(?P<i>0|-1)\s*\]')
_PY_PRINT_GLOB = re.compile(r'(?m)^[ \t]*print\(\s*(sorted\(\s*)?(?:glob\.)?glob\([^()\n]*\)\s*(?(1)\))\s*\)[ \t]*$')   # a line holding only print(glob(p)): a look, no check
_PY_GLOB_ONLY = re.compile(r'(sorted\(\s*)?glob\.glob\([^)]*\)(?(1)\s*\))|\[\s*(\w+)\s+for\s+\2\s+in\s+glob\.glob\([^)]*\)\s*\]')   # v = glob(p) / sorted(...) / [x for x in ...]


def _py_find(spec, n):
    """(module file, package folders) of dotted n from its top-level spec: a module (file, []); a package (__init__.py or None, folders);
    a part no folder holds: (None, None)."""
    dirs = list(spec.submodule_search_locations or [])
    f = spec.origin if spec.origin and spec.origin.endswith('.py') else None
    for part in n.split('.')[1:]:
        pkg = next((os.path.join(d, part) for d in dirs if os.path.isfile(os.path.join(d, part, '__init__.py'))), None)
        mod = next((os.path.join(d, part + '.py') for d in dirs if os.path.isfile(os.path.join(d, part + '.py'))), None)
        ns = [os.path.join(d, part) for d in dirs if os.path.isdir(os.path.join(d, part))]
        if pkg:
            dirs, f = [pkg], os.path.join(pkg, '__init__.py')
        elif mod:
            dirs, f = [], mod
        elif ns:
            dirs, f = ns, None
        else:
            return None, None
    return f, dirs


def _py_defs(f):
    """Top-level names module file f defines; None: names it makes at run time (globals() writes, setattr, sys.modules, __getattr__,
    import *) or unreadable."""
    import ast
    if not f:
        return None   # a .pyd / .so / sourceless module: no source to read
    try:
        with open(f, encoding='utf-8') as fh:
            src = fh.read()
        tree = ast.parse(src)
    except (OSError, SyntaxError, ValueError):
        return None
    if re.search(r'\bglobals\(\)\s*(\[[^\]]*\]\s*=(?!=)|\.(update|setdefault)\()|\bsetattr\(|sys\.modules\[', src):
        return None   # a globals() read (kitbag's plugin hand-off) makes no name
    have = set()
    for s in tree.body:
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            have.add(s.name)
        elif isinstance(s, (ast.Import, ast.ImportFrom)):
            if any(a.name == '*' for a in s.names):
                return None
            have |= {(a.asname or a.name).split('.')[0] for a in s.names}
        else:   # names an if / try at the top makes
            have |= {x.id for x in ast.walk(s) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
            have |= {x.name for x in ast.walk(s) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
            have |= {a.asname or a.name.split('.')[0] for x in ast.walk(s) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
    return None if '__getattr__' in have else have


def _py_uses(code, al):
    """(names read as al.x, names set as al.x = ... or asked for by hasattr) in code."""
    import io
    import tokenize
    if not al:
        return [], set()
    asked = set(re.findall(rf'''\bhasattr\(\s*{re.escape(al)}\s*,\s*['"](\w+)''', code))   # the code tests for it itself
    try:   # strings and comments blanked: 'write dirs.yaml' reads no attribute
        ls = code.splitlines(True)
        at = [0]
        for x in ls:
            at.append(at[-1] + len(x))
        cut = [(at[t.start[0] - 1] + t.start[1], at[t.end[0] - 1] + t.end[1]) for t in tokenize.generate_tokens(io.StringIO(code).readline)
               if t.type in (tokenize.STRING, tokenize.COMMENT, getattr(tokenize, 'FSTRING_MIDDLE', -1))]
        for a, b in reversed(cut):
            code = code[:a] + ' ' * (b - a) + code[b:]
    except (tokenize.TokenError, SyntaxError, IndexError):
        pass
    return re.findall(rf'(?<![\w.]){re.escape(al)}\.(\w+)\b', code), asked | set(re.findall(rf'(?<![\w.]){re.escape(al)}\.(\w+)\s*=(?!=)', code))


def _py_no_name(n, where, w, have, home=''):
    import difflib
    near = difflib.get_close_matches(w, sorted(have), 3, 0.5)
    return f"kit guard: {n} ({where}) has no {w}{'; it is in ' + home if home else ''}{'; near: ' + ', '.join(near) if near else ''}: use a name it has (Grep 'def ' / Glob in it) (script-fault py-attr)."


def py_attr_miss(code, n, spec):
    """from <n> import x / <n or its alias>.x of a name the local module does not define; from <package n> import x naming no module,
    folder or __init__ name, or x's alias.y its module lacks -> deny text (faults 2026-12-04 / 12-09: a guessed helper or module name);
    names made at run time or an unreadable file -> ''."""
    import importlib.machinery
    f, dirs = _py_find(spec, n)
    if dirs is None:   # a dotted part no folder holds (faults 2026-12-16: import pokey.lib.user_cmd, a module that exists nowhere)
        at, up = list(spec.submodule_search_locations or []), n.split('.')[0]
        for part in n.split('.')[1:]:
            nxt = [os.path.join(d, part) for d in at if os.path.isdir(os.path.join(d, part))]
            if not nxt and any(os.path.isfile(os.path.join(d, part + s)) for d in at for s in importlib.machinery.all_suffixes()):
                return ''   # a module (.py, .pyd, .so, .pyc): its own names are not read here
            if not nxt:
                have = {x[:-3] for d in at for x in _ls(d, False) if x.endswith('.py')} | {x for d in at for x in _ls(d, True)}
                return _py_no_name(up, ', '.join(at), part, {x for x in have if not x.startswith(('_', '.'))})
            at, up = nxt, up + '.' + part
        return ''
    if not f and not dirs:
        return ''   # a .pyd / .so / sourceless module
    imps = [(w, a or w) for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code) for w, a in re.findall(r'(\w+)(?:\s+as\s+(\w+))?', m.group(1))]
    if dirs:   # a package: each imported part is a module, a folder or an __init__ name
        init = _py_defs(f) if f else set()
        for w, al in imps:
            sub = next((os.path.join(d, w + '.py') for d in dirs if os.path.isfile(os.path.join(d, w + '.py'))), None)
            if sub and not (init and w in init):   # __init__ may bind the name to another object (from .api import api)
                have, (used, sets) = _py_defs(sub), _py_uses(code, al)
                miss = next((x for x in dict.fromkeys(used) if have is not None and x not in have | sets and not x.startswith('__')), None)
                if miss:
                    return _py_no_name(f'{n}.{w}', sub, miss, have)
            elif init is not None and w not in init and not any(os.path.isdir(os.path.join(d, w)) for d in dirs):
                parts = {x[:-3] for d in dirs for x in _ls(d, False) if x.endswith('.py')} | {x for d in dirs for x in _ls(d, True)}
                return _py_no_name(n, ', '.join(dirs), w, {x for x in parts | init if not x.startswith(('_', '.'))})
        for m in re.finditer(rf'\bimport\s+{re.escape(n)}(?:\s+as\s+(\w+))?(?![\w.])', code):   # import <package>; <package>.x (faults 2026-12-21: _kit.log_file)
            used, sets = _py_uses(code, m.group(1) or (n if '.' not in n else ''))
            if re.search(rf'\bsetattr\(\s*{re.escape(m.group(1) or n)}\s*,', code):
                continue   # the code makes names at run time
            for w in dict.fromkeys(used):
                if init is None or w in init | sets or w.startswith('__') or any(os.path.exists(os.path.join(d, w + s)) for d in dirs for s in ('', *importlib.machinery.all_suffixes())):
                    continue
                homes = [os.path.join(d, x) for d in dirs for x in _ls(d, False) if x.endswith('.py') and w in (_py_defs(os.path.join(d, x)) or ())]
                own = [p for p in homes if re.search(rf'^(def|class)\s+{w}\b|^{w}\s*=', open(p, encoding='utf-8').read(), re.M)]   # its definer over a re-import
                home = os.path.basename((own or homes or [''])[0])[:-3]
                return _py_no_name(n, ', '.join(dirs), w, init, f'{n}.{home}: from {n}.{home} import {w}' if home else '')
        return ''
    have = _py_defs(f)
    if have is None:
        return ''
    want = [w for w, _ in imps]
    for m in re.finditer(rf'\bimport\s+{re.escape(n)}(?:\s+as\s+(\w+))?(?![\w.])', code):
        used, sets = _py_uses(code, m.group(1) or (n if '.' not in n else ''))
        want, have = want + used, have | sets
    miss = next((w for w in dict.fromkeys(want) if w not in have and not w.startswith('__')), None)
    return _py_no_name(n, f, miss, have) if miss else ''


def py_name_miss(code):
    """python -c code reading a global name no line sets, imports or defines (not a builtin) -> deny text (faults 2026-12-04..09:
    NameError load_json, KIT_DIR); exec / eval / globals() / import * / del (names made or dropped at run time): ''."""
    import ast
    import builtins
    if re.search(r'\b(exec|eval|globals|locals|vars|__import__)\s*\(|\bimport\s+\*|__builtins__|\bdel\s', code):
        return ''
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, TypeError):
        return ''
    # a name bound in any scope counts (no scope rules: never a false deny); annotations are lazy (PEP 649): not read
    lazy = {id(x) for n in ast.walk(tree) for a in (getattr(n, 'annotation', None), getattr(n, 'returns', None)) if a is not None for x in ast.walk(a)}
    have = set(dir(builtins))
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            have.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            have.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            have |= {(a.asname or a.name).split('.')[0] for a in n.names}
        elif isinstance(n, ast.arg):
            have.add(n.arg)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            have.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            have.add(n.rest)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            have |= set(n.names)
    read = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in lazy]
    miss = next((x for x in read if x not in have and not x.startswith('__')), None)
    if not miss:
        return ''
    ln = next((k for k, x in enumerate(code.splitlines(), 1) if re.search(rf'(?<![\w.]){re.escape(miss)}\b', x)), 0)
    return (f'kit guard: python -c reads {miss} (line {ln}) but no line sets, imports or defines it: NameError at run time; '
            'set or import it first (a kitbag plugin\'s names: kitbag.plugin(\'<x>\')) (script-fault py-name).')


def py_log_rows(code):
    """python -c code indexing a kit log row (for r in read_log(...): r['k']) by a key write_log does not always write -> deny text, else ''
    (faults 2026-12-23: rows of one event differ by kit version). A name bound to anything else too, a key it tests or sets, a try: no guess."""
    import ast
    if 'read_log(' not in code or not re.search(r'\b_kit\b', code) or re.search(r'\bexcept\b|\bsuppress\(|\bdef\s+read_log\b', code):
        return ''
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, TypeError):
        return ''
    nodes, binds, known = list(ast.walk(tree)), {}, {}   # binds: name -> [(is a loop target, its value)]
    for n in nodes:
        if isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name):
            known[id(n.target)] = (True, n.iter)
        elif isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            known[id(n.targets[0])] = (False, n.value)
    for n in nodes:
        if isinstance(n, ast.arg):
            binds.setdefault(n.arg, []).append((False, None))
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            binds.setdefault(n.id, []).append(known.get(id(n), (False, None)))

    def rows(e, seen=()):
        """e is a list of log rows: read_log(...), a list / sorted / filter comprehension of one, or a name holding only that."""
        if isinstance(e, ast.Name):
            return e.id in seen or e.id in binds and all(not loop and rows(v, (*seen, e.id)) for loop, v in binds[e.id])
        if isinstance(e, ast.Call):
            f = getattr(e.func, 'attr', None) or getattr(e.func, 'id', '')
            return f == 'read_log' or f in ('list', 'sorted', 'reversed', 'tuple') and bool(e.args) and rows(e.args[0], seen)
        if isinstance(e, (ast.ListComp, ast.GeneratorExp)):
            g = e.generators[0]
            return len(e.generators) == 1 and isinstance(e.elt, ast.Name) and isinstance(g.target, ast.Name) and e.elt.id == g.target.id and rows(g.iter, seen)
        return isinstance(e, ast.BoolOp) and rows(e.values[0], seen)
    row = {n for n, b in binds.items() if all(loop and rows(v) for loop, v in b)}
    sure = {'at', 'event', 'stream', 'script', 'verb'}
    for n in nodes:   # a key the code tests, reads by .get or sets itself
        if isinstance(n, ast.Compare):
            sure |= {x.value for x in getattr(n.left, 'elts', [n.left]) if isinstance(x, ast.Constant)}
        elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store) and isinstance(n.slice, ast.Constant):
            sure.add(n.slice.value)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'update':
            sure |= {k.arg for k in n.keywords}
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ('get', 'setdefault') and n.args and isinstance(n.args[0], ast.Constant):
            sure.add(n.args[0].value)
    bad = sorted({(n.lineno, n.value.id, n.slice.value) for n in nodes if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and isinstance(n.value, ast.Name)
                  and n.value.id in row and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str) and n.slice.value not in sure})
    if not bad:
        return ''
    ln, v, k = bad[0]
    every = ', '.join(dict.fromkeys(f'{a}[{b!r}]' for _, a, b in bad))   # all in one deny, not one a try
    return (f"kit guard: from line {ln}: {every} read from kit log rows, which do not all have the same keys (an older kit wrote fewer): KeyError. "
            f"Use {v}.get({k!r}) for each, or ({v}.get({k!r}) or {{}}) before .items() (script-fault data-shape).")


def py_script_miss(path, code, raw='', cwd=None, args=()):
    """An agent's own work/ script whose kit import cannot load -> the deny text (faults 2026-12-07: QA scripts put <kit>/skills on sys.path
    for pokey.lib, which lives in <kit>/kitlib); sys.path[0] is its own folder, relative inserts follow cwd (None: unknown, no guess);
    sys.argv[N] (+ '<literal>') reads its literal path argument (faults 2026-12-11: sys.path.insert(0, sys.argv[1]) lacked kitlib for _kit);
    a third-party module: no note (its runner may differ)."""
    folded = py_argv(code, args) if args else code
    if not re.search(r'sys\.argv\[\s*\d+\s*\]\s*[-+%.\[(]|[+%]\s*sys\.argv', folded):   # still built from argv: no guess
        code = folded
    if re.match(r'(test_.*|.*_test|conftest)\.py$', os.path.basename(path), re.I):
        return None   # pytest sets the path
    if plug := _py_plugin_deny(code):
        return plug   # fails under any sys.path, a built one too (faults 2026-12-21: kit + '/kitlib/bossy' fell through to _kit)
    if not _PY_SYSPATH.search(code):
        d = os.path.dirname(os.path.abspath(path)).replace('\\', '/')
        if not raw or '/work/' not in d + '/' or re.search(r'sys\.path|\bsite\.|\brunpy\b', code) or 'PYTHONPATH' in raw or _py_try_import(code):   # raw '': a Write, the runner unknown
            return None   # no literal sys.path of its own: the runner (PYTHONPATH, -m, pytest) sets it; no guess
        import importlib.machinery   # its own module beside it needs the kit (faults 2026-12-24: ev.py -> proto.py -> _kit)
        near = [(x, s) for x in _py_import_names(code) if (s := importlib.machinery.PathFinder.find_spec(x.split('.')[0], [d]))]
        try:
            for f in glob.glob(os.path.join(glob.escape(d), '*.py')):   # any module beside it may set the path for the rest
                with open(f, encoding='utf-8', errors='replace') as fh:
                    if os.path.basename(f)[:-3] in _py_import_names(code) and _PY_SETPATH.search(fh.read()):
                        return None
            return (_py_kit_dep_miss(code, near, [d], kit_lib=os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))) or {}).get('deny')
        except Exception:   # a finder's own error: no guess (a guard crash blocks the call)
            return None
    try:
        im = py_import_miss(code, os.path.dirname(os.path.abspath(path)).replace('\\', '/'), raw, what=os.path.basename(path), cwd=cwd)
    except Exception:   # a finder's own error: no guess (a guard crash blocks the call)
        return None
    deny = (im or {}).get('deny') or ''
    return deny if 'script-fault py-import)' in deny else None   # the attr / importlib rules read prose in a whole file: python -c only


def py_chdir_arg(path, code, args, cwd, later=''):
    """An agent's own script that runs os.chdir(sys.argv[K]) before it opens sys.argv[N] (or a name set only from them), given a
    relative path that a later step of the call names again (later: the call from the script name on) -> the deny text (faults 2026-12-22: cat-dump.py changed to the
    kit root, wrote old-cat.json there, the next step read it from cwd). One chdir only; any other target (__file__, a computed path): no guess."""
    names = {}
    for m in re.finditer(r'^\s*(\w+)\s*=\s*(.+?)\s*$', code, re.M):   # a name set once from sys.argv[N]; set again from anything else: dropped
        v = re.fullmatch(r'sys\.argv\[\s*(\d+)\s*\]', m.group(2))
        if v and m.group(1) not in names:
            names[m.group(1)] = v.group(1)
        else:
            names[m.group(1)] = None
    cds = list(re.finditer(r'\bos\.chdir\(\s*(?:sys\.argv\[\s*(\d+)\s*\]|(\w+))\s*\)', code))
    if len(re.findall(r'\bos\.chdir\(', code)) != 1 or len(cds) != 1 or not cwd:
        return None
    cd = cds[0]
    if not (cd.group(1) or names.get(cd.group(2))):
        return None   # the target is not a sys.argv word
    for m in re.finditer(r'\bopen\(\s*(?:sys\.argv\[\s*(\d+)\s*\]|(\w+)\s*[,)])', code[cd.end():]):
        n = int(m.group(1) or names.get(m.group(2)) or 0)
        a = args[n - 1] if 0 < n <= len(args) else ''
        if (a and a[:1] != '-' and not re.search(r'[$`~*?]', a) and not is_rooted(a) and not re.match(r'^[A-Za-z]:', a)
                and len(re.findall(rf'(?<![\w./\\-]){re.escape(a)}(?![\w-])', later)) > 1):   # later = the call from its args on: named again, read from cwd
            return (f"kit guard: {_leaf_name(path)} runs os.chdir() before it opens sys.argv[{n}] ({a}, a relative path), so the file is "
                    f"opened in the folder it changes to, not {cwd}: pass {_join_path(cwd, a).replace(chr(92), '/')} (script-fault path-missing).")
    return None


def _py_try_import(code):
    """An import (statement, import_module, __import__) inside a try body: the code handles its own miss -> True."""
    import ast
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return bool(re.search(r'\btry\s*:[\s\S]*?\bimport', code))   # unparsable: the old guess
    tries = (ast.Try,) + ((ast.TryStar,) if hasattr(ast, 'TryStar') else ())
    return any(isinstance(n, (ast.Import, ast.ImportFrom)) or (isinstance(n, ast.Call) and getattr(n.func, 'attr', getattr(n.func, 'id', '')) in ('import_module', '__import__'))
               for t in ast.walk(tree) if isinstance(t, tries) for s in t.body for n in ast.walk(s))


_OTHER_PY = re.compile(r'activate|VIRTUAL_ENV|\b(uv|poetry|pipenv|pdm|hatch|conda)\s+run\b|\bpy\s+-\d|python\d')   # another python than the guard's runs it


def _is_std(top):
    """A stdlib or builtin module name."""
    import sys
    return top in sys.builtin_module_names or top in getattr(sys, 'stdlib_module_names', ())


def _kitlib_of(p):
    """The kitlib folder p lies in (or is), else ''."""
    m = re.match(r'(?i)^(.*?[\\/]kitlib)(?=[\\/]|$)', p or '')
    return m.group(1) if m else ''


def _py_version_miss(code, names, raw, where):
    """<pkg>.__version__ / from <pkg> import __version__ of a package (first on where: the call's sys.path) whose __init__ defines none
    -> deny text (faults 2026-12-04..21: playwright.__version__ six times); another python (venv, uv run), a try, or names made at run time -> ''."""
    import importlib.machinery
    if _OTHER_PY.search(raw) or re.search(r'\btry\s*:', code):
        return ''
    for top in dict.fromkeys(n.split('.')[0] for n in names):
        if _is_std(top):
            continue
        if not re.search(rf'(?<![\w.]){re.escape(top)}\.__version__\b|\bfrom\s+{re.escape(top)}\s+import\s[^\n;]*\b__version__\b', code):
            continue
        spec = importlib.machinery.PathFinder.find_spec(top, where)
        have = _py_defs(spec.origin) if spec and (spec.origin or '').endswith('__init__.py') else None
        if have is not None and '__version__' not in have:
            return (f'kit guard: {top} defines no __version__ (AttributeError): '
                    f'import importlib.metadata as m; print(m.version({top!r})) (script-fault py-attr).')
    return ''


def _py_import_names(code):
    """Top names a code imports: import / from statements and importlib.import_module('<literal>'), relative ones dropped."""
    names = []
    for m in _PY_IMP.finditer(code):
        names += [m.group('f')] if m.group('f') else [re.split(r'\s+as\s+', x.strip())[0] for x in m.group('i').split(',')]
    names += _PY_IMPMOD.findall(code)   # importlib.import_module('<literal>') loads like an import (faults 2026-12-09)
    return [n for n in dict.fromkeys(names) if n and not n.startswith('.')]


def _py_plugin_deny(code):
    """A kitbag_<x> plugin imported straight -> the deny text ('' none): it fails under any sys.path (no kitbag names, no _kit path)."""
    plug = next((n for n in _py_import_names(re.sub(r'(?s)(\'\'\'|""").*?\1', '', code)) if re.match(r'kitbag_\w+$', n)), None)   # an import line inside a string is text
    return (f"kit guard: {plug} is a kitbag plugin: it gets kitbag's names (KIT_DIR, load_json, read) only through kitbag: "
            f"import kitbag; m = kitbag.plugin('{plug[7:]}') (script-fault kit-plugin).") if plug else ''


def py_import_miss(code, dir_, raw, what='python -c', cwd=''):
    """A python -c import that cannot load -> {'deny'} naming where the module lives (faults 2026-12-05: No module named, 'bossy' is not
    a package, NameError from a kitbag_<x> plugin imported straight); a guess (non-literal sys.path, an import inside try, cwd unknown) -> None
    (faults 2026-12-10: any except, even round a page wait, skipped the check)."""
    import importlib.machinery
    import sys
    names = _py_import_names(code)
    if (re.search(r'(?<!from )\bimportlib\.util\.', code) and re.search(r'\bimport\s+([\w.]+\s*,\s*)*importlib\b(?!\.)', code)
            and not re.search(r'\bimport\s+([\w.]+(\s+as\s+\w+)?\s*,\s*)*importlib\.util\b|\bfrom\s+importlib(\.util)?\s+import\b', code)):
        return {'deny': 'kit guard: import importlib does not load importlib.util (AttributeError): import importlib.util (script-fault py-attr).'}
    plug = _py_plugin_deny(code)
    if plug:
        return {'deny': plug}
    kit_tests = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))), 'kitlib', 'tests')
    real = _py_import_names(re.sub(r'(?s)(\'\'\'|""").*?\1', '', code))   # an import line inside a string is text
    t = next((n for n in real if what == 'python -c' and 'kitlib' in code + (dir_ or '') and re.fullmatch(r'test_\w+', n) and glob.glob(os.path.join(kit_tests, '**', n + '.py'), recursive=True)), '')
    if t and not _py_try_import(code):   # whatever the code does to the path (faults 2026-12-25: after os.chdir)
        return {'deny': f'kit guard: python -c imports a test module ({t}): its tests need the runner\'s setup (conftest, fixtures, '
                        f'sys.path): python -m pytest <its file>::<test> (kit tests: kit_tests.py) (script-fault py-import).'}
    specs = [m.group('f') for m in _PY_SPECFILE.finditer(code)] if 'exec_module(' in code else []
    scan = _PY_IMPMOD.sub('', code)
    if (not dir_ or not names or _py_try_import(code) or re.search(r'importlib\.|import_module|__import__|runpy|os\.chdir|\bsite\.|\bfrom\s+sys\s+import\b|\bimport\s+sys\s+as\b', _PY_SPECLOAD.sub('', scan) if specs else scan)
            or re.search(r'PYTHONPATH', raw)
            or code.count('sys.path') != len(_PY_SYSPATH.findall(code))):
        return None   # a path or import the code builds itself
    front, back = [], []
    for m in _PY_SYSPATH.finditer(code):
        if m.group('op'):
            front.insert(0, m.group('p'))
        elif m.group('op2'):
            back.append(m.group('p2'))
        else:
            front = re.findall(r'[\'"]([^\'"\r\n]*)[\'"]', m.group('l')) + front
    rel = dir_ if cwd == '' else cwd   # a script: relative inserts follow the shell's cwd, its own folder comes first
    if not rel and any(not is_rooted(p) for p in front + back):
        return None
    here = [p if is_rooted(p) else _join_path(rel, p) for p in front] + [dir_]
    back = [p if is_rooted(p) else _join_path(rel, p) for p in back]
    for p in here + back:   # the warm guard server would keep a then-missing folder cached as None
        sys.path_importer_cache.pop(p, None)
    kit_lib = os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))
    env = [p for p in sys.path if p and not os.path.abspath(p).lower().startswith(kit_lib.lower())]
    if what == 'python -c' and (ver := _py_version_miss(code, names, raw, here + back + [p for p in sys.path if p])):
        return {'deny': ver}
    pf, found = importlib.machinery.PathFinder, []
    for n in names:
        top = n.split('.')[0]
        if _is_std(top) or re.search(rf'(>\s*|\btee\s+(-\S+\s+)*|\b(cp|mv|install|Copy-Item|Move-Item)\s+(-\S+\s+)*\S+\s+|\b(Set-Content|Out-File|Add-Content)\s+(-\w+\s+)*|open\(\s*[\'"])\S*\b{top}\.py\b', raw):
            continue   # the call writes it first (faults 2026-12-09: a bossy.py path in an argument skipped the check)
        spec = pf.find_spec(top, here)
        if spec and spec.origin in (None, 'namespace') and '.' in n and not pf.find_spec(n.split('.')[1], list(spec.submodule_search_locations or [])):
            spec = None   # a folder without __init__.py that lacks the part (<kit>/skills/pokey: pokey.lib lives in <kit>/kitlib)
        if spec:
            parts = [os.path.basename(spec.origin or '')[:-3]] + n.split('.')[1:] + [w for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code) for w in re.findall(r'(\w+)(?:\s+as\s+\w+)?', m.group(1))]
            if what == 'python -c' and any(re.fullmatch(r'test_\w*|\w+_test|conftest', p) for p in parts if p):
                return {'deny': f'kit guard: python -c imports a test module ({n}): its tests need the runner\'s setup (conftest, fixtures, '
                                f'sys.path): python -m pytest <its file>::<test> (kit tests: kit_tests.py) (script-fault py-import).'}
            if '.' in n and spec.submodule_search_locations is None and '__path__' in (_py_defs(spec.origin) or set()):
                spec = pf.find_spec(top, [os.path.dirname(os.path.dirname(spec.origin))]) or spec   # a kit entry setting __path__ is its folder's package: same checks
            if '.' in n and spec.submodule_search_locations is None:
                org = os.path.normpath(spec.origin)
                up = os.path.dirname(os.path.dirname(org))
                return {'deny': f'kit guard: {n}: {org} is a module, not the package {top}/ (its folder is on sys.path before {up}): put only '
                                f'{up} on sys.path, or with {os.path.dirname(org)} on it import the part straight (script-fault py-import).'}
            own = any('kitlib/' not in x and re.search(r'\w\.py\b', x) for x in re.split(r'[\s;&|]+', raw.partition(code.strip()[:20])[0]))   # a script of the caller runs first: it may write the name
            if not own and (miss := py_attr_miss(code, n, spec)):
                return {'deny': miss}
            found.append((n, spec))
            continue
        if (any(f.find_spec(top, None) for f in sys.meta_path if f is not pf and hasattr(f, 'find_spec'))
                or pf.find_spec(top, env) or pf.find_spec(top, back)):
            continue
        lib = (_kitlib_of(dir_) or kit_lib).replace('\\', '/')
        at = ([f'sys.path.insert(0, {lib!r})'] if os.path.isdir(os.path.join(lib, top)) else
              [f'sys.path.insert(0, {lib!r}); from {d} import {top}' if os.path.isfile(os.path.join(lib, d, '__init__.py')) else f'sys.path.insert(0, {lib + "/" + d!r})'
               for d in _ls(lib, True) if os.path.isfile(os.path.join(lib, d, top + '.py'))
               and (what == 'python -c' or not os.path.isfile(os.path.join(lib, d, '__init__.py')))])   # a script's bare name (markdown): third-party, not _kit.markdown
        if not at:   # a third-party module: the command's python (venv, uv / poetry run, py -3.x) may differ from the guard's
            if _OTHER_PY.search(raw):
                return None
            venv, up = '', dir_
            for _ in range(8):   # the repo root is a few folders up
                venv = venv or next((os.path.join(up, v) for v in ('.venv', 'venv') if up and os.path.isdir(os.path.join(up, v))), '')
                up = _split_path(up) if up else ''
            how = f'the repo venv ({venv}) python, or crafty.py check' if venv else f'pip list; Glob {top}.py'
            return {'note': f'kit guard: {what} imports {n}, which this python lacks ({how}) (script-fault py-import).'}
        return {'deny': f'kit guard: {what} imports {n}, which its sys.path ({dir_} + its inserts) does not hold: a kit module: {at[0]} (script-fault py-import).'}
    loads = [f for f in (p if is_rooted(p) else _join_path(rel, p) for p in specs if rel or is_rooted(p))
             if os.path.isfile(f) and not re.search(r'(?i)[\\/]kitlib[\\/]', f)]   # outside kitlib: its own sys.path setup finds no kit
    return _py_kit_dep_miss(code, found, here + back, loads, kit_lib)


def _py_sets_path(src):
    """A module that edits sys.path before its first top-level kit import (faults 2026-12-11: a sys.path.append inside a later
    function of bossy/lib/usage.py runs only when called, its _kit import still failed)."""
    first = next((m.start() for m in _PY_TOPIMP.finditer(src) if not _is_std((m.group(1) or m.group(2)).split('.')[0])), -1)
    return any(m.start() < first for m in _PY_SETPATH.finditer(src))


def _py_kit_dep_miss(code, found, path, loads=(), kit_lib=''):
    """A kit module the code loads whose own top-level kit import that sys.path lacks -> {'deny'} (faults 2026-12-09: from lib import
    guard_scripts with only kitlib/crafty on sys.path: No module named '_kit'); a loaded module that edits sys.path itself -> None.
    loads: files run by spec_from_file_location outside a kitlib folder, checked against kit_lib even when they edit sys.path
    (a kit module copied to a work folder: its own setup finds no kit, faults 2026-12-09)."""
    import importlib.machinery
    pf, files = importlib.machinery.PathFinder, []
    for n, spec in found:
        if spec.origin and spec.origin.endswith('.py'):
            files.append((n, spec.origin))
        for m in re.finditer(rf'\bfrom\s+{re.escape(n)}\s+import[ \t]+([\w \t,]+)', code):   # from pkg import submodule
            for w in re.findall(r'(\w+)(?:\s+as\s+\w+)?', m.group(1)):
                files += [(f'{n}.{w}', os.path.join(d, w + '.py')) for d in spec.submodule_search_locations or [] if os.path.isfile(os.path.join(d, w + '.py'))]
    srcs = []
    for n, f in files:
        try:
            with open(f, encoding='utf-8', errors='replace') as fh:
                srcs.append((n, f, fh.read()))
        except OSError:
            continue
    for n, f, src in srcs:
        if (part := _py_part_miss(n, f, src, path)):
            return part   # checked before the own-path skip: the module's own inserts may miss its parts' folders
    if any(_py_sets_path(s) for _, _, s in srcs):
        srcs = []   # it puts its own folders on sys.path
    for f in loads:
        try:
            with open(f, encoding='utf-8', errors='replace') as fh:
                srcs.append((os.path.basename(f), f, fh.read()))
        except OSError:
            continue
    for n, f, src in srcs:
        lib = _kitlib_of(f) or (kit_lib if f in loads or re.search(r'[\\/]work[\\/]', f) else '')   # an agent's own module beside its script too
        if not lib:
            continue
        for a, b in _PY_TOPIMP.findall(src):
            dep = a or b
            top = dep.split('.')[0]
            if _is_std(top) or not pf.find_spec(top, [lib]):
                continue   # not a kit module
            fd = os.path.dirname(f)   # a loaded file also finds its own folder and its literal inserts
            s = pf.find_spec(top, path + [fd] + [p if is_rooted(p) else _join_path(fd, p) for m in _PY_SYSPATH.finditer(src) for p in [m.group('p') or m.group('p2')] if p]
                             if f in loads else path)
            if s and not ('.' in dep and s.submodule_search_locations is None):
                continue
            kl = lib.replace('\\', '/')
            return {'deny': f'kit guard: {n} ({f}) imports {dep}, which its sys.path does not hold as a package: put {kl} first: '
                            f'sys.path.insert(0, {kl!r}), then import it by its full name (script-fault py-import).'}
    return None


_PY_PART = re.compile(r'(?m)^_part\(\s*[\'"](\w+)[\'"]')   # a column-0 _part('x'): <stem>_x.py runs in the module's namespace


def _py_part_miss(n, f, src, path):
    """A kit module's part (_part('x') -> <stem>_x.py, exec'd in its namespace) whose top-level kit import neither the call's sys.path,
    a top-level import of the module nor any sys.path line of the module names -> {'deny'} (faults 2026-12-22: video_detect.py import
    kitbag after a video.py edit put only kitlib on sys.path)."""
    import importlib.machinery
    pf, lib = importlib.machinery.PathFinder, _kitlib_of(f)
    if not lib:
        return None
    fd, stem = os.path.dirname(f), os.path.basename(f)[:-3]
    seen = set()
    for m in _PY_PART.finditer(src):
        x, before = m.group(1), src[:m.start()]   # only lines above this _part ran before it (a later function's insert is too late)
        if x in seen:
            continue
        seen.add(x)
        sets = ' '.join(re.findall(r'(?m)^.*\bsys\.path\b.*$', before)).replace('"', "'")
        try:
            with open(os.path.join(fd, f'{stem}_{x}.py'), encoding='utf-8', errors='replace') as fh:
                part = fh.read()
        except OSError:
            continue
        for a, b in _PY_TOPIMP.findall(part):
            top = (a or b).split('.')[0]
            if _is_std(top) or re.search(rf'(?m)^(from|import)\s+{re.escape(top)}\b', before):
                continue   # stdlib, or already in sys.modules
            home = next((d for d in [lib] + [os.path.join(lib, s) for s in _ls(lib, True)] if pf.find_spec(top, [d])), '')
            if not home or pf.find_spec(top, path + [fd]) or re.search(rf"[/\\']{re.escape(os.path.basename(home))}'", sets):
                continue
            kl = home.replace('\\', '/')
            return {'deny': f'kit guard: {n} ({f}) runs its part {stem}_{x}.py, which imports {top} at load, but no sys.path line of {stem}.py '
                            f'above _part({x!r}) puts {kl} on it (ModuleNotFoundError): add it beside {stem}.py\'s top-level sys.path edit (script-fault py-import).'}
    return None


def py_shell_expand(code, raw):
    """python -c "<code>": each $X / ${X} as bash expands it when the call sets X to a literal first (shell_var); '<code>': unchanged
    (faults 2026-12-09: KeyError 'body' from glob.glob('$O/evidence/...')[0])."""
    at = raw.find(code.strip()[:40]) if raw and '$' in code else -1
    if at < 0 or not re.search(r'-c\s+"\s*$', raw[:at]):
        return code
    pre = re.sub(r'(?:^|[;&|\n(])\s*(?:export\s+)?\w+=[^;&|\n]*', '', raw[:at])   # the steps before the code, minus the X= sets

    def sub(m):   # $X an earlier step names (-Save "$F") may be a file that step writes: unchanged
        n = m.group(1).strip('{}')
        v = None if re.search(rf'\$(?:{n}\b|\{{{n}\}})', pre) else shell_var(m.group(0), raw)
        return m.group(0) if v is None else v
    return re.sub(r'\$(\w+|\{\w+\})', sub, code)


def py_argv(code, args):
    """python -c "<code>" <path> ...: sys.argv[N] (+ '<literal>') -> that literal path word (faults 2026-12-10: KeyError 'next' from
    open(sys.argv[1]); 2026-12-11: sys.path[:0] = [sys.argv[1] + '/..'] lacked kitlib for _kit)."""
    lit = [a if re.search(r'[\\/.]', a) and not re.search(r'^~|[$`*?\'"{]', a) else None for a in args]   # ~ and {a,b}: the shell's to expand

    def sub(m):
        n, more = int(m.group(1)), re.match(r'\s*[-+*/%.\[(]', m.string[m.end():])   # more built on it: no guess
        return repr(lit[n - 1] + (m.group(3) or '')) if 0 < n <= len(lit) and lit[n - 1] and not more else m.group(0)
    un = re.search(r'(?m)^[ \t]*(\w+(?:[ \t]*,[ \t]*\w+)+)[ \t]*=[ \t]*sys\.argv\[\s*1\s*:\s*\d*\s*\]', code)   # W, B = sys.argv[1:3]; W + '/kitlib'
    for name, word in zip(re.findall(r'\w+', un.group(1)) if un else (), lit):
        if word and len(re.findall(rf'(?<![\w.]){name}\s*=(?!=)|\bfor\s+{name}\b|(?<![\w.]){name}\s*,[^=\n]*=(?!=)', code)) <= 1:   # set again: no guess
            code = re.sub(rf'''(?<![\w.]){name}\s*\+\s*(['"])([^'"\\\r\n]*)\1''', lambda m, w=word: repr(w + m.group(2)), code)
    return re.sub(r'''\bsys\.argv\[\s*(\d+)\s*\](?:\s*\+\s*(['"])([^'"\\\r\n]*)\2)?''', sub, code)


def py_const_open(code):
    """f = '<literal>' (set once, no loop target) and open(f ...) -> open('<literal>' ...) (faults 2026-12-10: AttributeError .get over a name holding the file)."""
    for m in re.finditer(r'(?:^|[;\n])[ \t]*(\w+)[ \t]*=[ \t]*(r?([\'"])[^\'"\r\n{}$*?%]+\3)[ \t]*(?=[;\n]|$)', code):
        v = re.escape(m.group(1))
        if _const_ok(code, m.group(1)):
            code = re.sub(rf'(?<![\w.])open\(\s*{v}(?=\s*[,)])', lambda _m: 'open(' + m.group(2), code)
    return code


def _const_ok(code, name):
    """name is bound once and only read as the file of a builtin open() in read mode (no parameter, loop target, import, write)."""
    import ast
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    ns = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == name]
    reads = {id(c.args[0]) for c in ast.walk(tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == 'open' and c.args
             and not any(isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search('[wax+]', a.value) for a in c.args[1:2] + [k.value for k in c.keywords if k.arg == 'mode'])}
    return (sum(not isinstance(n.ctx, ast.Load) for n in ns) == 1 and all(id(n) in reads for n in ns if isinstance(n.ctx, ast.Load))
            and not any(isinstance(n, ast.arg) and n.arg == name or isinstance(n, ast.alias) and (n.asname or n.name) == name for n in ast.walk(tree)))


def _loop_end(code, m):
    """End offset of the for-block m heads (a one-line body: its own line); an open after the loop reads one item only."""
    nl = code.find('\n', m.end())
    if nl < 0 or code[m.end():nl].strip():
        return len(code) if nl < 0 else nl
    e = re.search(rf'(?m)^(?!{re.escape(m.group("ind"))}[ \t]+\S|[ \t]*$)', code[nl + 1:])
    return nl + 1 + e.start() if e else len(code)


def _loop_body(code, m):
    """The statements of the for loop m heads; None: the parser cannot read the code or does not find the loop."""
    import ast
    try:
        return next((list(n.body) for n in ast.walk(ast.parse(code)) if isinstance(n, ast.For) and n.lineno == code.count('\n', 0, m.start('v')) + 1), None)
    except (SyntaxError, ValueError):
        return None


def _rebound(code, m, at):
    """The name of the loop m heads gets another value in its body before code[at:] (f += x, f, g = ..., with ... as f): the open there reads another file."""
    import ast
    tree = [n for b in _loop_body(code, m) or () for n in ast.walk(b)]
    own = {id(x) for c in tree if isinstance(c, ast.comprehension) for x in ast.walk(c.target)}   # a comprehension's name is its own
    return any(isinstance(n, ast.Name) and n.id == m.group('v') and isinstance(n.ctx, ast.Store) and id(n) not in own
               and (n.lineno, n.col_offset) < (code.count('\n', 0, at) + 1, at - code.rfind('\n', 0, at) - 1) for n in tree)


def _own_break(code, m):
    """The for loop m heads has a break of its own (not an inner loop's, not text); code the parser cannot read (a shell $N in it): any break in the text."""
    import ast
    todo = _loop_body(code, m)
    if todo is None:
        return bool(re.search(r'(?m)(?:^|[:;])[ \t]*break\b', code[m.end():_loop_end(code, m)]))
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Break):
            return True
        todo += n.orelse if isinstance(n, (ast.For, ast.AsyncFor, ast.While)) else ast.iter_child_nodes(n)   # an inner loop's else is outside it
    return False


def py_loop_files(code):
    """for f in ['a.json', 'b.json']: ... open(f) (or open(f + '.json')) once, or for r in (1, 2): ... open(f'run{r}.json') once -> one code per file (the loop
    replaced by f = <item>; if 1:, the open by the file literal), else [] (faults 2026-12-21: print(f) kept open(f) unwalked; an f-string path)."""
    if re.search(r'[\'"][wax]\+?b?[\'"]', code):
        return []
    src = code
    for m in re.finditer(r'(?m)^(?P<ind>[ \t]*)for[ \t]+(?P<v>\w+)[ \t]+in[ \t]*[\[(](?P<l>(?:\s*(?:([\'"])[^\'"\r\n{}$*?%]+\4|\d+(?!\d))(?:\s*,)?){1,6})\s*[\])][ \t]*:', code):
        v, items = m.group('v'), re.findall(r'([\'"])([^\'"\r\n]+)\1|(\d+)', m.group('l'))
        if len(items) == 1 and src[m.start('l') - 1] == '(' and not m.group('l').endswith(','):
            continue   # ('a.json') is no tuple: the loop reads its letters
        code = src[:m.end()] + re.sub(rf'''\bopen\(\s*(?:(['"])(?P<a>[^'"\r\n{{}}\\]*)\1\s*\+\s*)?{v}\s*\+\s*(['"])(?P<b>[^'"\r\n{{}}\\]*)\3(?=\s*[,)])''',
                                       lambda c: f"open(f'{c['a'] or ''}{{{v}}}{c['b']}'", src[m.end():])   # open('e/' + n + '.json') read as its f-string (faults 2026-12-23)
        op = list(re.finditer(rf'\bopen\(\s*(?:{v}|f([\'"])(?P<t>[^\'"\r\n{{}}]*\{{{v}\}}[^\'"\r\n{{}}]*)\1)(?=\s*[,)])', code))
        if len(op) == 1 and m.end() < op[0].start() < _loop_end(code, m) and not re.search(rf'\b{v}\s*=(?!=)', code) \
                and (op[0].group('t') or all(q and re.search(r'\.\w{2,5}$', x) for q, x, _ in items)) and not _rebound(code, m, op[0].start()):
            break   # the first loop whose own open reads its name (a loop over numbers before it opens nothing)
    else:
        return []
    o, out = op[0], []
    if _own_break(code, m):
        items = items[:1]   # it may stop early: only the first file is certain
    for q, x, n in items:   # the source's own quoting: a path keeps its backslashes as written
        lit = o.group(1) + o.group('t').replace('{' + v + '}', x or n) + o.group(1) if o.group('t') else q + x + q
        out.append(code[:m.start()] + f"{m.group('ind')}{v} = {q + x + q if q else n}\n{m.group('ind')}if 1:" + code[m.end():o.start()] + f'open({lit}' + code[o.end():])
    return out


def _load_certain(code, lds):
    """Every json load line runs: no branch, short-circuit, loop skip or deferred call in the code (py_loop_files' `if 1:` is no branch)."""
    body = re.sub(r'(?m)^[ \t]*if 1:[ \t]*$', '', code)
    if re.search(r'(?m)^[ \t]*(elif|while|for|def|class|with)\b|\b(if|and|or|lambda|continue|break|return)\b', body):
        return False
    ind = min((len(ln) - len(ln.lstrip()) for ln in body.splitlines() if ln.strip()), default=0)
    return all(len(ln) - len(ln.lstrip()) == ind for ln in lds)


_SAVE_LIT = 'pokey-save.json'   # stands for a file an earlier pokey.py api -Save step of the same call writes
_POKEY_SAVE = re.compile(r'\bpokey(?:\.py)?\b[^;&|\n]*?\sapi\b[^;&|\n]*?\s-Save\s+["\']?(?P<s>[^\s"\';&|]+)')


def py_save_open(code, raw, at, dir_=''):
    """json.load(open(<the file an earlier pokey.py api -Save step writes>)) -> (code opening _SAVE_LIT, the -Save layout with unknown
    values, the path as written), else (code, None, '') (faults 2026-12-09: for a in d / d.get('body', d) over {meta, request, response})."""
    names = {re.sub(r'\.json$', '', _leaf_name(m.group('s'))) for m in _POKEY_SAVE.finditer(raw[:at])} if raw and at and at > 0 else set()
    m = re.search(r'\bjson\.load\(\s*open\(\s*r?([\'"])(?P<f>[^\'"\r\n]+)\1', code) if names else None
    one = names and not m and len(re.findall(r'\bglob\(', code)) == 1
    g = _PY_GLOB.search(code) if one else None   # v = glob.glob('<dir>/*<name>*.json'); open(v[0]) (faults 2026-12-14)
    fg = None if g or not one else re.search(r'(?m)^(?P<ind>[ \t]*)for[ \t]+(?P<v>\w+)[ \t]+in[ \t]+glob\.glob\(\s*r?(?P<q>[\'"])(?P<p>[^\'"\r\n]+)(?P=q)\s*\)[ \t]*:', code)   # for f in glob(p): open(f) (faults 2026-12-21)
    gp = (g or fg).group('p') if g or fg else ''
    leaf = _leaf_name(gp).lower()
    pick = g and _PY_GLOB_PICK.fullmatch(g.group('e').strip()) and len(re.findall(rf"\bopen\(\s*{g.group('v')}\s*[,)]", code)) == 1 \
        and len(re.findall(rf"\b{g.group('v')}\s*=(?!=)", code)) == 1   # v = glob(p)[0]; open(v) (faults 2026-12-22)
    ok = (pick or g and re.fullmatch(r'glob\.glob\([^)]*\)', g.group('e').strip()) and re.search(rf"\bopen\(\s*{re.escape(g.group('v'))}\[\s*(0|-1)\s*\]", code)
          or fg and len(re.findall(rf"\bopen\(\s*{fg.group('v')}\s*[,)]", code)) == 1 and not re.search(rf"\b{fg.group('v')}\s*=(?!=)", code))
    if ok and any(n.lower() in leaf and fnmatch.fnmatch(n.lower() + '.json', leaf) for n in names) \
            and not re.search(r'[*?\[]', re.sub(r'[^\\/]*$', '', gp)) \
            and not glob.glob(gp if is_rooted(gp) or re.match(r'^[A-Za-z]:', gp) or not dir_ else _join_path(dir_, gp)):   # a file there now: no layout guess
        if fg:
            out = code[:fg.start()] + f"{fg.group('ind')}{fg.group('v')} = {_SAVE_LIT!r}\n{fg.group('ind')}if 1:" + code[fg.end():]
            return re.sub(rf"\bopen\(\s*{fg.group('v')}(?=\s*[,)])", lambda _m: f'open({_SAVE_LIT!r}', out), _save_doc(), gp
        out = code[:g.start('e')] + (repr(_SAVE_LIT) if pick else f'[{_SAVE_LIT!r}]') + code[g.end('e'):]
        out = re.sub(rf"\bopen\(\s*{re.escape(g.group('v'))}" + (r'(?=\s*[,)])' if pick else r'\[\s*(0|-1)\s*\]'), lambda _m: f'open({_SAVE_LIT!r}', out)
        return out, _save_doc(), g.group('p')
    if not m or re.sub(r'\.json$', '', _leaf_name(m.group('f'))) not in names:
        return code, None, ''
    f = m.group('f')
    if '$' not in f and os.path.isfile(f if is_rooted(f) or re.match(r'^[A-Za-z]:', f) or not dir_ else _join_path(dir_, f)):
        return code, None, ''   # a file there now (maybe another one of the same name): no layout guess
    return code[:m.start('f')] + _SAVE_LIT + code[m.end('f'):], _save_doc(), m.group('f')


def _save_doc():
    u = _J_UNK   # the layout kitlib/pokey/lib/api.py writes (pokey SKILL.md step 3); body: whatever the server sent
    return {'meta': dict.fromkeys(('code', 'check', 'target', 'tenant', 'user', 'at', 'durationMs', 'tool'), u),
            'request': dict.fromkeys(('method', 'url', 'headers', 'body'), u), 'response': dict.fromkeys(('status', 'headers', 'body'), u)}


def _alone(raw, at):
    """Only cd / export / VAR= run before raw[at:] (steps split on && || ; | & newline): no earlier step writes what it reads."""
    return at >= 0 and all(re.match(r'\s*(cd\s|export\s|\w+=\S*\s*$|$)', s) for s in re.split(r'&&|\|\||[;|\n]|(?<![<>])&(?!>)', raw[:at].rstrip())[:-1])   # 2>&1 / &> are redirects; rstrip: code opening on a new line (faults 2026-12-22)


def py_glob_one(code, dir_, raw='', at=None):
    """v = glob.glob('<literal>') matching one file, opened as v[0] / v[-1] -> the code with that file literal; else the code unchanged
    (faults 2026-12-08: KeyError 'events' read from the one pokey -Save file a glob found). Only cd / export / VAR= run before it
    (another step may write the file the glob finds); wildcards in the last path part only (no tree walk inside the hook).
    at: where the code starts in raw (None: found from the code, which py_shell_expand may have changed)."""
    m = _PY_GLOB.search(code) if dir_ and len(re.findall(r'\bglob\(', code)) == 1 else None
    pick = _PY_GLOB_PICK.fullmatch(m.group('e').strip()) if m else None   # v = sorted(glob(p))[-1]: v is the path itself (faults 2026-12-09)
    if not m or not (pick or _PY_GLOB_ONLY.fullmatch(m.group('e').strip())) or re.search(r'[*?\[]', re.sub(r'[^\\/]*$', '', m.group('p'))):
        return code
    if not _alone(raw, (raw.find(code.strip()[:40]) if raw else 0) if at is None else at):
        return code
    v, p = re.escape(m.group('v')), m.group('p')
    hits = glob.glob(p if is_rooted(p) or re.match(r'^[A-Za-z]:', p) else _join_path(dir_, p))
    if pick:
        hits = [sorted(hits)[int(pick.group('i'))]] if hits and (pick.group('s') or len(hits) == 1) else []
        if not hits or not os.path.isfile(hits[0]) or not re.search(rf'\bopen\(\s*{v}\s*[,)]', code):
            return code
        lit = repr(hits[0].replace('\\', '/'))
        out = code[:m.start('e')] + lit + code[m.end('e'):]
        return re.sub(rf'\bopen\(\s*{v}(?=\s*[,)])', lambda _m: 'open(' + lit, out)
    if len(hits) != 1 or not os.path.isfile(hits[0]) or not re.search(rf'\bopen\(\s*{v}\[\s*(0|-1)\s*\]', code):
        return code
    lit = repr(hits[0].replace('\\', '/'))
    out = code[:m.start('e')] + '[' + lit + ']' + code[m.end('e'):]
    return re.sub(rf'\bopen\(\s*{v}\[\s*(0|-1)\s*\]', lambda _m: 'open(' + lit, out)


def loop_work():
    """What the unrolled loops of one call may cost: [file walks left, end time]; past either the rest runs unchecked."""
    return [60, time.monotonic() + 5]   # a hook has 30 s

_PY_FIRST_OPEN = re.compile(r"""(?:\s*(?:(?:import|from)\s[^;\n#]*|(?!(?:import|from)\b)\w+\s*=\s*(?:(?:collections\.)?(?:Counter|OrderedDict|list|dict|set)\(\)|\[\]|\{\}|\d+)[ \t]*)[;\n])*"""
                            r"""\s*(?:for\s+\w+\s+in\s+|with\s+|\w+\s*=\s*)?open\([^()\n]*\)(?![^\n]*\bif\b)""")   # the first open alone; one way to read each blank: no backtracking


def _kit_path_names(code):
    """Literal names of real kit_path(...) calls; an own def or a try: none."""
    import ast
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    if any(isinstance(n, ast.Try) or (isinstance(n, ast.FunctionDef) and n.name == 'kit_path') for n in ast.walk(tree)):
        return []
    return [n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, 'attr', getattr(n.func, 'id', '')) == 'kit_path'
            and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)]


def py_file_read(code, dir_, raw, args=(), depth=0, work=None):
    """Flag missing literal file/module reads (with near-match suggestions) or unverified direct key indexing on json.load results.
    args: the words after the -c code (sys.argv[1:]). depth: loops unrolled so far; work: loop_work(), shared by the whole call."""
    try:
        im = py_import_miss(code, dir_, raw)
    except Exception:   # a finder's own error: no guess (a guard crash blocks the call)
        im = None
    if im:
        return im
    own = os.path.normcase(os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__))))
    if all(os.path.normcase(os.path.abspath(p)).startswith(own) for p in re.findall(r'[\'"]([^\'"\r\n]*\.kit-worktrees[^\'"\r\n]*)[\'"]', code)):   # another copy may define the name
        bad = next((n for n in _kit_path_names(code) if n != 'runtime' and n not in paths.MAP['runtime'] and n not in paths.MAP['durable']), '')
        if bad:
            near = difflib.get_close_matches(bad, [*paths.MAP['runtime'], *paths.MAP['durable']], 4, 0.4)
            return {'deny': f'kit guard: kit_path({bad!r}) is no name (KeyError); near: {", ".join(near) or "none"}; all: kitlib/crafty/kit.example.json _paths (script-fault data-shape).'}
    at0, src = raw.find(code.strip()[:40]) if raw else 0, code.strip()
    code, save_doc, save_f = py_save_open(py_glob_one(py_argv(py_const_open(py_shell_expand(code, raw)), args), dir_, raw, at0), raw, at0, dir_)
    if re.search(r'\b(exists|isfile|is_file|glob)\(|\bwalk\(|listdir\(', _PY_PRINT_GLOB.sub('', code), re.I):
        return None   # the code checks or lists itself
    caught = re.search(r'\bexcept\b', code)
    if caught:   # sure to raise: an open with only imports and empty values before it (faults 2026-12-24: for l in open(<guess>): try: json.loads(l))
        sure = _PY_FIRST_OPEN.match(code) if _alone(raw, at0) else None
        if not sure or not all(_is_std(n.split('.')[0]) for n in _py_import_names(sure.group(0))):
            return None   # its own module may make the file
        code = sure.group(0)
    src_n = _PY_PRINT_GLOB.sub('', src)   # a printed glob guards no open and names no file twice (faults 2026-12-22)
    raw_n = raw.replace(src, src_n) if src in raw else raw
    opens = [m.group('f') for m in _PY_OPEN.finditer(code)
             if not re.search(r'^\s*,\s*[\'"][^\'"]*[wax+]|\bmode\s*=\s*[\'"][^\'"]*[wax+]', m.group('rest'), re.I)]   # a write mode: made here
    loops = []
    if not re.search(r'([\'"])[wax]\+?b?\1', code, re.I):
        for lm in re.finditer(r'\bfor\s+(?P<v>\w+)\s+in\s*[\[(](?P<l>[^\])\r\n]*)[\])]', code):   # for f in ['a.json', ...]: open(f)
            if re.search(rf'\bopen\(\s*{lm.group("v")}\s*[,)]', code, re.I):   # open(n + '.json'): n is no file name
                loops += [m.group('f') for m in re.finditer(r'([\'"])(?P<f>[^\'"{}$*?%]+\.\w{2,5})\1', lm.group('l'))]
        for lm in re.finditer(r'\bfor\s+(?P<v>\w+)\s+in\s+sys\.argv\[\s*1\s*:\s*\]', code):   # for f in sys.argv[1:]: open(f) (faults 2026-12-14)
            if re.search(rf'\bopen\(\s*{lm.group("v")}\s*[,)]', code) and not re.search(r'\bif\b', code):   # a bare open(f) over every word
                loops += [a for a in args if a[:1] not in ('-', '~') and re.search(r'[\\/.]', a) and not re.search(r'[$`*?\'"{]', a)]

    def resolve(f):
        f = drive_path(f.replace('\\\\', '\\'))
        if re.match(r'^[A-Za-z]:|^\\\\', f):
            return f
        return _join_path(dir_, f) if dir_ and not is_rooted(f) else None   # /x and no cwd: unknown
    for f in dict.fromkeys(opens + loops):
        p = resolve(f) if f != _SAVE_LIT else None
        if not p or os.path.isfile(p):
            continue
        leaf = _leaf_name(p)
        if _named_twice(raw_n, leaf, src_n):
            continue   # named twice: an earlier step may write it (a grep / ls / git ls-files of it writes nothing: faults 2026-12-11)
        up = _split_path(p)
        if not up or not _split_path(up):
            continue
        if not os.path.isdir(up):   # a missing folder on the way (faults 2026-12-20: a deps store with no node_modules)
            have, miss = up, ''
            while have and _split_path(have) and not os.path.isdir(have):
                have, miss = _split_path(have), _leaf_name(have)
            if have and _split_path(have) and _alone(raw, at0) and not _named_twice(raw_n, miss, src_n):   # an earlier step (npm ci, clone, unzip) may make it
                return {'deny': f'kit guard: the python code opens {f}, but the folder {up} does not exist (nearest existing: {have}): Glob the real file there first (script-fault path-missing).'}
            continue
        stem = leaf[:6]
        near = [x for x in _ls(up, False) if x.lower().startswith(stem.lower())][:8]
        deep, queue = [], [(up, 0)]
        while queue and len(deep) < 3:   # EnumerateFiles(up, leaf, depth 2)
            d, lv = queue.pop(0)
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_file() and e.name.lower() == leaf.lower() and len(deep) < 3:
                            deep.append(d.rstrip('\\/') + os.sep + e.name)
                        elif e.is_dir() and lv < 2:
                            queue.append((e.path, lv + 1))
            except OSError:
                pass
        has = f"found at: {', '.join(deep)}" if deep else f"{up} holds: {', '.join(near)}" if near else f'{up} has no {stem}* file'
        return {'deny': f'kit guard: the python code opens {f}, which does not exist ({has}): open the real file (Glob finds it); a file made first: check os.path.exists (script-fault path-missing).'}
    for m in _PY_OPEN.finditer(code) if _alone(raw, at0) else ():   # no earlier step makes the folder   # open('<folder>/x', 'w') into a folder that is not there (faults 2026-12-14: FileNotFoundError writing findings.json)
        if not re.search(r'^\s*,\s*[\'"][^\'"]*[wax]|\bmode\s*=\s*[\'"][^\'"]*[wax]', m.group('rest'), re.I) or code[:m.start()].endswith('.') \
                or re.search(r'mkdir|makedirs|exist_ok|New-Item|-OutDir|-Save|\bis_?dir\(|chdir\(|copytree\(|extract(all)?\(|unpack_archive\(|\bmove\(|rename\(|subprocess|os\.system\(', src + raw):
            continue
        p = resolve(m.group('f'))
        up = _split_path(p) if p else None
        if up and _split_path(up) and not os.path.isdir(up):
            have = _split_path(up)
            while have and _split_path(have) and not os.path.isdir(have):
                have = _split_path(have)
            return {'deny': f'kit guard: the python code writes {m.group("f")}, but the folder {up} does not exist (nearest existing: {have}): os.makedirs({up!r}, exist_ok=True) first (script-fault path-missing).'}
    if caught:
        return None
    each = py_loop_files(code) if depth < 2 else []   # 6 files a loop: two loops deep at most; for f in ['a.json', 'b.json']: json.load(open(f)): each file's walk, one at a time (faults 2026-12-16: .get on a str in the 2nd file)
    if each:
        work = work or loop_work()
        for c in each:
            work[0] -= 1
            if work[0] < 0 or time.monotonic() > work[1]:
                return None
            if (r := py_file_read(c, dir_, raw, args, depth + 1, work)) and 'data-shape' in str(r):
                return r
        return None
    # keys: one json.load of one literal file this command does not write (a note: Counter, regex groups, second sources stay possible)
    jl, cut = _PY_JL.search(code), None
    if (not jl and (jt := _PY_JT.search(code))   # t = open(x).read(); json.loads(t[t.find('{'):]), each json.loads on t (... if ... else json.loads(t)) (faults 2026-12-08)
            and not re.search(r'\bjson\.load\(', code)):   # another json.loads(x) is walked: unknown text there, a string value parsed
        tv = re.escape(jt.group('v'))
        cuts = [(m.group('c') or '', bool(m.group('e'))) for m in re.finditer(   # t[t.find('{'):] or up to its last } (t.rindex('}')+1)
            rf'\bjson\.loads\(\s*{tv}\s*(?:\[\s*{tv}\.(?:find|index)\(\s*([\'"])(?P<c>[{{\[])\1\s*\)\s*:\s*(?P<e>{tv}\.r(?:find|index)\(\s*([\'"])[}}\]]\4\s*\)\s*\+\s*1\s*)?\]\s*)?\)', code)]
        jl, cut = (jt, list(dict.fromkeys(cuts))) if cuts and len(cuts) == len(re.findall(rf'\bjson\.loads\(\s*{tv}\b', code)) else (None, None)   # another cut (t[5:]): no guess
    if (not jl or (cut is None and len(re.findall(r'\bjson\.load\(', code)) != 1)   # a json.loads too: no other source below, so it parses the document's own text (faults 2026-12-08)
            or len(re.findall(r'\bopen\(', code)) - len(_PY_WOPEN.findall(code)) - len(_py_text_reads(code)) != 1   # a second file read: its keys are not the first one's; a write or a text read is no source
            or re.search(r'\bsys\.(argv|stdin)|\bopen\(\s*(?![rR][\'"])[A-Za-z_]|\.read_(text|bytes)\(|\bcsv\.|environ\[|urlopen|requests\.|subprocess', code, re.I)):
        return None
    f = save_f or (jl or jt).group('f')
    p = resolve(f)
    if not save_doc and (not p or _named_twice(raw, _leaf_name(p), src) or not os.path.isfile(p) or os.path.getsize(p) > JSON_WALK_MAX_BYTES):   # cap up from 256 KB: big report files are walked too (fault 2026-12-18: a 1.7 MB report, an empty filtered list indexed [0]); the walk's budget still bounds the cost
        return None
    dv_rx = r'\b(\w+)\s*=\s*' + (r'json\.load\(\s*open\(' if cut is None else rf"json\.loads\(\s*{jt.group('v')}\b")   # cut set: jl is the text read jt

    def own(k):   # a key the code makes itself
        q = re.escape(k)
        return re.search(rf'([\'"]){q}\1\s*:|\[\s*([\'"]){q}\2\s*\]\s*([-+*/|&]|//)?=(?!=)|\b{q}\s*=(?!=)', code, re.I)
    want = [] if save_doc else list(dict.fromkeys(k for k in ((m.group('k1') or m.group('k2')) for m in _PY_WANT.finditer(code)) if not own(k)))
    try:
        text = ''
        if not save_doc:
            with open(p, encoding='utf-8-sig') as fh:
                text = fh.read()
        for i, (c, e) in enumerate(cut or [('', False)]):   # the code's own cuts (the text from its first { or [): the first that parses
            try:
                doc = save_doc or json.loads(text[text.find(c):text.rfind('}' if c == '{' else ']') + 1 if e else None] if c else text)
                break
            except ValueError:
                if i == len(cut or ['']) - 1:
                    raise
    except ValueError as e:   # Python's json message, not .NET's
        lds = [ln for ln in code.splitlines() if re.search(r'\bjson\.loads?\(', ln)]   # each load unindented and unconditional: a certain crash
        if str(e).startswith('Extra data') and not re.search(r'\bexcept\b|raw_decode|suppress\(', code) and all(ln == ln.lstrip() and not re.search(r'\bif\b', ln) for ln in lds):
            return {'deny': f'kit guard: {f} holds more than one JSON document or text after it ({str(e).splitlines()[0]}): json.JSONDecoder().raw_decode(text[text.find(<first {{ or [>):])[0] reads the first; a .jsonl: one json.loads per line (script-fault json-extra).'}
        if str(e).startswith('Expecting value') and not re.search(r'\bexcept\b|raw_decode|suppress\(', code) and lds and _load_certain(code, lds):   # faults 2026-12-17: empty evidence files, a failed writer hidden by 2>/dev/null
            what = 'does not start with JSON' if getattr(e, 'pos', 0) == len(text) - len(text.lstrip()) else 'breaks off mid-document (a cut or half-written file)'
            return {'deny': f'kit guard: {f} {what} ({str(e).splitlines()[0]}): empty or cut means the writer that made it failed and hid the error (check its exit code, rerun it); kitbag.py shape {f} shows what it holds (script-fault data-shape).'}
        return {'note': f'kit guard: {f} is not one JSON document ({str(e).splitlines()[0]}): a .jsonl is one json.loads per non-empty line; kitbag.py shape {f} shows what it holds (script-fault data-shape).'}
    except OSError:
        return None
    dv = re.search(dv_rx, code)
    for lm in re.finditer(rf'\bfor\s+(\w+)\s+in\s+{re.escape(dv.group(1)) if dv else "@"}(?:\[\s*([\'"])([^\'"\r\n]+)\2\s*\]|\.get\(\s*([\'"])([^\'"\r\n]+)\4\s*\))\s*:', code):
        k, lv = lm.group(3) or lm.group(5), lm.group(1)   # for x in d['k']: x.get(...) over an object walks its keys (faults 2026-12-04: 'str' has no 'get')
        if isinstance(doc, dict) and isinstance(doc.get(k), dict) and re.search(rf'\b{lv}(\.get\(|\[\s*[\'"])', code) and '.items()' not in code:
            return {'deny': f"kit guard: {f}[{k!r}] is an object ({json_shape(doc[k])[:200]}): a for loop over it yields its keys (str); "
                            f"loop over [{k!r}].items() or .values() (script-fault data-shape)."}
    try:   # the reads run on the real document: the first one Python would refuse (a key one item lacks, .get on a string)
        hit = py_json_walk(code, doc, src=jl.group('v') if 'v' in jl.re.groupindex else None)
    except Exception:   # the walk's own error: no guess (a guard crash blocks the call)
        hit = None
    walk = {'deny': f'kit guard: {f}: line {hit[0]} `{hit[1]}` fails on this file: {hit[2]}. kitbag.py shape {f} prints the tree; test the key '
                    '(.get, in, isinstance) (script-fault data-shape).'} if hit else None
    miss = json_keys(doc, want) if want else []
    if not miss:   # a key found deeper only: indexed straight off the loaded document, the top level must hold it (faults 2026-12-04: KeyError 'checks')
        v = dv
        head = rf'\b{re.escape(v.group(1))}' if v else r'json\.load\(\s*open\([^)]*\)\s*\)' if cut is None else r'(?!)'
        again = v and (len(re.findall(rf'\b{re.escape(v.group(1))}\s*=(?!=)', code)) > 1   # a reassigned name is no longer the document
                       or re.search(rf'\b{re.escape(v.group(1))}{_PY_LOADED_PART}', code))   # nor a part of it
        top = [] if again else [m.group(2) for m in re.finditer(head + r'\[\s*([\'"])([^\'"\r\n]{1,80})\1\s*\]', code) if not own(m.group(2))]
        miss = [k for k in dict.fromkeys(top) if not isinstance(doc, dict) or k not in doc]
        if miss:
            tl = f'top level keys: {", ".join(map(str, list(doc)[:12]))}' if isinstance(doc, dict) else f'a top level {type(doc).__name__}, not an object'
            why = f'kit guard: {f}[{miss[0]!r}]: the top level has no such key ({tl}); kitbag.py shape {f} prints the tree (script-fault data-shape).'
            q = re.escape(miss[0])
            tested = re.search(rf'([\'"]){q}\1\s+(not\s+)?in\b|\.get\(\s*([\'"]){q}\3|\bisinstance\(|\bif\b[^:\n]*\belse\b', code)   # a branch may skip it
            return (walk or {'note': why}) if tested else {'deny': why}   # a note let the KeyError run anyway (faults 2026-12-05)
        return walk
    if walk:
        return walk
    shape = json_shape(doc)
    if _ulen(shape) > 400:
        shape = shape[:400] + '...'
    keys = ', '.join(f"'{k}'" for k in miss)
    return {'note': f'kit guard: {f} has no key {keys} at any depth; it holds {shape}. kitbag.py shape {f} prints the tree; index the keys it has (script-fault data-shape).'}
