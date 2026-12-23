"""kitbag_faults.py (plugin): agents' failed commands -> recurring script-fault items, a JSON file's type tree, the program
behind a console window that pops up.

  python -X utf8 kitlib/bossy/kitbag.py faults [next] [--n 3] [--days 7] [--all] [--json]   # recurring script-fault items
  python -X utf8 kitlib/bossy/kitbag.py shape <file|-> [--depth 3] [--get <path>,...]   # a JSON file's type tree before code indexes it
  python -X utf8 kitlib/bossy/kitbag.py popups [--minutes 30]   # Windows: the program behind each console window that pops up

kitbag.py loads it and shares its own names (out, run, log_file, kit_path).
Sections: L16-366 faults · L368-491 popups
Exit codes: 0 ok · 1 faults next: an open item · 2 usage error.
"""
import datetime, glob, json, os, re, sys, time
import os.path as osp
from _kit.config import claude_project_dir

# ---- faults: agents' failed commands -> signatures -> recurring script-fault items (owner 2026-11-25; supervise FAULTS ACT)
# (class, output rx, command rx, prevention, since): first match wins; a prevention shipped on `since` (a day, or its UTC landing minute); a hit after it = a leak
FAULT_GUARD = 'guard (crafty lib/guard_scripts.py): '
FAULT_KIT = r'\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video)\.(ps1|py|mjs)\b'   # a kit verb in the command
FAULT_DATA = r"^(KeyError: |json\.decoder\.JSONDecodeError: Expecting value|IndexError: list index out of range|TypeError: ('\w+' object is not subscriptable|(string|list) indices must be integers)|AttributeError: '(str|list|dict|NoneType|int|float|bool)' object has no attribute )"   # a value of another shape than the code assumed
PY_CALL = r'(?<!\.)\bpy(thon[\d.]*)?(\.exe)?'   # a python call; a .py path before it runs nothing
FAULT_OWN_PY = PY_CALL + r'\s+(?:-X\s+\S+\s+|-I\s+)*(?!-)(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b'   # the caller's own script file
FAULT_OWN_PY += r'|\b(?P<pyv>\w+)=(?!\S*\b(crafty|bossy|pokey|envy|phoney|reversy|devtools|kitbag\w*|browser|video|kit_tests)\.py)\S+\.py\b[\s\S]*' + PY_CALL + r'\s+(-X\s+\S+\s+)?"?\$\{?(?P=pyv)\b'   # S=<own>.py; python $S (faults 2026-12-10)
FAULT_LIVE = r'sys\.stdin|\bfrom\s+(?!(' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*)\s)\w+\s+import\s+\*|(?:^|[;\n"]\s*)import\s+(?:\w+\s*,\s*)*(?P<hm>(?!(?:' + '|'.join(sorted(sys.stdlib_module_names)) + r'|kitbag\w*|crafty|bossy|pokey|envy|phoney|reversy|devtools|_kit|yaml|toml|numpy|pandas|openpyxl)\b)\w+)\b[\s\S]*\b(?P=hm)\.\w+\(|\|\s*py(thon[\d.]*)?(\.exe)?\s|\bpokey\.py\s+api\b[^\n]*\s-Save\s+(?P<sv>[\w.-]+)[^\n]*?[;&|]\s*[^\n]*\s-c\s[^\n]*\b(?P=sv)\.json\b|\burlopen\(|' +FAULT_OWN_PY   # piped JSON, an own helper's call (import h; h.call; requests too), a -Save file the same call writes, a stdlib HTTP read (faults 2026-12-21: json.load(urlopen(u))), or the caller's own script file
FAULT_SHAPE = FAULT_GUARD + ('python -c json.load(open(<one literal file, sys.argv[n] naming one or a $X the call sets, the one file a literal glob finds, or sorted(glob)[-1]>)): its reads run on the real file first ([k], [n], .get, .items, for loops, comprehensions, next(<generator>), any() / all(), the if tests '
                             'the data decides); the first one Python would refuse (a key one item lacks, .get on a string, a loop over null) is denied with the line and '
                             'the value\'s shape; files up to 4 MB are walked; a key the file lacks at any depth or a second document: noted; '
                             'a file with no JSON at all (empty - the writer failed and hid it - or not starting with one) under an unconditional load: denied; '
                             'a text cut at t.find(\'<literal>\') the file lacks (indented JSON) into json.loads / raw_decode: denied; helper kitbag.py shape <file|->; '
                             'the file an earlier pokey.py api -Save step of the same call writes (by name, v = glob(p); open(v[0]), v = glob(p)[0]; open(v) or for f in glob(p); python -c or python - <<EOF): walked on its layout {meta, request, response}; '
                             'a kit verb\'s --json / -Json > <f> then a python of the same call indexing <f>: denied (run it alone, kitbag.py shape <f>); a store into the data walks the reads before it; '
                             'f = \'<file>\' set once then open(f), for f in [\'a.json\', \'b.json\']: open(f) (f read again too) or for r in (1, 2): open(f\'run{r}.json\') one file at a time, a text read parsed by json.loads and re-parsed by a second json.loads(x) / json.dump are walked too; a path built at run time (base + name in a loop) is not walked: kitbag.py shape <file> first, per file; python -I <own>.py reading a live call: class data-live')
FAULT_PATH = FAULT_GUARD + ('cd / git -C to a missing folder (typed, a $var the same call sets, or a for-loop word list), absolute or relative to the tracked cwd (unless its own 2>/dev/null, || or test -d of that folder) names the nearest parent\'s folders; '
                            'python <missing x.py>, pwsh -File <missing script> and python -c opening a missing literal file (open(\'x\'), for f in [\'x\'] and for f in sys.argv[1:] with its words; a grep / ls or a print(glob(...)) of the name in the same call does not skip it; code opening on a new line after cd counts as alone) name the near files, for f in <words>; do python -c "open(sys.argv[N])" $f with a word naming no file (a glob matching nothing) is denied with [ -e "$f" ] || continue, a missing folder on the way its nearest existing one; python -c open(\'<folder>/x\', \'w\') into a missing folder is denied with os.makedirs; python <work/ script> whose code runs os.chdir() before it opens sys.argv[N] given a relative path is denied with the absolute path; pyflakes - (a file named \'-\' to it) runs without the \'-\' and reads stdin')   # ref-ok: classifies agents' past shell faults
def _kit_mods():
    """Kit module names (kitlib folders, their .py files and lib/ files): a missing one is the guard's, never a repo venv's."""
    lib, out = osp.join(KIT_DIR, 'kitlib'), {'kitlib', 'lib'}
    for d in (x for x in (os.listdir(lib) if osp.isdir(lib) else []) if osp.isdir(osp.join(lib, x))):
        out.add(d)
        for sub in (osp.join(lib, d), osp.join(lib, d, 'lib')):
            out.update(n[:-3] for n in (os.listdir(sub) if osp.isdir(sub) else []) if re.fullmatch(r'\w+\.py', n))
    return '|'.join(sorted(out, key=len, reverse=True))
FAULT_CLASSES = [
    ('ps-case-clash', None, None, FAULT_GUARD + 'a work/agents .ps1 with $a and $A in one scope is denied at Write / Edit and before it runs', '2026-11-25'),   # ref-ok: classifies agents' past shell faults (history text)
    ('tool-missing', r'No such tool available: \w+', None, 'accepted: this agent type has no PowerShell tool and no hook sees a missing tool; skills/crew/SKILL.md "Files and waits" names the fallback (python -X utf8 <x.ps1> from Bash)', ''),   # ref-ok: classifies agents' past shell faults (history text)
    ('py-shim-quote', r'goto :error|was unexpected at this time', None,FAULT_GUARD + 'bare python -c code with a newline, \\" or an unquoted & | < > ^ ( ) % through a .bat shim: write a .py', '2026-11-27'),
    ('msys-path', r'[A-Za-z]:[\\/]Program Files[\\/]Git[\\/](?!(bin|cmd|usr|mingw64|etc)\b)\w', None, FAULT_GUARD + 'a Git Bash /x argument to a Windows program (git too) runs with MSYS_NO_PATHCONV=1 (rewritten): a leading /x, =/x, "/x inside a pattern', '2026-12-02'),
    ('java-escape', r'illegal escape character', None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): javac names the illegal escape and its line', ''),
    ('wrapper-path', r"(mvnw|gradlew)(\.cmd|\.bat)?['\"]?:? (No such file|not found|is not recognized|command not found)|there is no POM in this directory", None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): the shell says the wrapper is not found; run it from the module root or crafty.py check -Dir', ''),
    ('sh-quote', r'unexpected EOF while looking for matching|syntax error near unexpected token|syntax error: unexpected end of file', None, FAULT_GUARD + 'bash -n before every Bash call; what breaks after bash -n passed: a command over guard.bashMaxChars, $\'\\r\' inside $(...); the timeout-python rewrite puts PYTHONUNBUFFERED=1 past a loop\'s do / an if\'s then (2026-12-23)', '2026-12-23'),
    ('ps-parse', r'ParserError|Unexpected token|Missing closing|string is missing the terminator|Missing expression', None, FAULT_GUARD + 'bash pwsh -Command payloads parsed first, a double-quoted one after Bash fills its $names; backticks in one; python -X utf8 <work/agents .ps1> and a heredoc-written .ps1 parsed before they run (a PowerShell tool call reports its own parse error)', '2026-12-01'),   # ref-ok: classifies agents' past shell faults (history text)
    ('state-moved', r'[\\/]\.state[\\/]+tracking\.json', None, 'accepted: guard rule retired 2026-11-27 (0 hits in 30 d): the one-off tracking.json move is done; tasks/<id>.json, bossy.py track show', ''),
    ('posix-path', r"No such file or directory: '/(tmp|[A-Za-z])/", None, FAULT_GUARD + 'a /tmp path inside python or node code (a /c/... from a $(...) expansion: not seen)', '2026-11-25'),   # arch-ok: matches agents' /tmp, writes none
    ('py-shell-source', r'SyntaxError: (unterminated string literal|unexpected character after line continuation)|re\.(PatternError|error): (unterminated character set|bad escape)', None, FAULT_GUARD + 'python -c inside pwsh -Command, sed -i with escaped backslashes on a .py, \\\\ the Bash tool halves (heredoc, \'...\', unquoted, \\\\\\\\ in "..." around python \'...\')', '2026-12-03'),   # ref-ok: classifies agents' past shell faults (history text)
    ('decide-wait-timeout', r'^Terminated\b', r'\bdecide\s+wait\b', FAULT_GUARD + 'a shell timeout around decide wait; its default -MaxMinutes 4 stays inside the 5 min prompt cache', '2026-11-25'),
    ('shell-timeout', r'^Terminated\b', r'(^|[;&|(]\s*)timeout\s', 'accepted: the caller\'s own shell timeout ended its own script (the limit it chose; crafty SKILL.md: the tool timeout or run_in_background)', ''),
    ('wait-expired', r'^\(Bash returned no output', r'(^|[;&|(]\s*)(timeout\s+\d+\s+(ba)?sh\s+-c\s+.[^\n]*?\buntil\b|PYTHONUNBUFFERED=1\s+timeout\s+\d+\s+py[^\n]*?\b(while\b|time\.sleep\(|for\b[^\n]*\brange\())', 'accepted: the caller\'s own bounded until-loop (or unbuffered python poll) ran out before its file showed the mark (skills/crew/SKILL.md "Waits": rerun it); exit 124, nothing failed', ''),
    ('timeout-silent', r'^\(Bash returned no output', r'(^|[;&|(]\s*)(\w+=\S+\s+)*timeout\s+(-\S+\s+)*\S+\s+(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s', 'accepted: guard (crafty lib/guard_scripts.py) runs timeout <n> python with PYTHONUNBUFFERED=1 (rewritten, 2026-12-08), so a silent end is the script\'s own hang before its first print (a wait, a browser step): print progress, or run_in_background past 120 s', ''),
    ('replace-miss', r'^Exception:( miss)?\s*$', r'ReadAllText', 'accepted: the caller\'s scripted replace stopped on its own miss check, nothing written (the Edit tool reports a miss itself)', ''),
    ('json-stderr', r'^json\.decoder\.JSONDecodeError: ', r'2>&1\s*\|\s*(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s|>\s*\S+\.json\s*2>&1|&>\s*\S+\.json', FAULT_GUARD + "2>&1 piped into a python that json-reads sys.stdin, or written into a .json file a later python of the call json-reads, is denied with 2>/dev/null, kitbag.py shape and pokey.py api -Save", '2026-12-11T08:00'),
    ('json-pokey-pipe', r'^json\.decoder\.JSONDecodeError: Expecting value', r'\bpokey\.py\s+api\b[^|;&\n]*\|\s*(\S*[\\/])?py(thon[\d.]*)?(\.exe)?\s', FAULT_GUARD + "pokey.py api piped into a python that json-reads sys.stdin (its stdout starts 'HTTP <status>') is denied with -Save <name> -OutDir <dir> and kitbag.py shape; script: a fault record keeps the command's last 300 chars, so a record scanned before a class ships relabels on its tail (2026-12-17 data-shape leak: cut before the pipe)", '2026-12-18T12:00'),
    ('json-fetch', r'^json\.decoder\.JSONDecodeError: Expecting value', r'\b(curl|wget|pokey\.py\s+api)\b[^;&|\n]*?(\s(-o|-O|--output)[\s=]+|\s>\s*)(?!/dev/null\b|-\s)\S+[\s\S]*\bjson\.loads?\(', FAULT_GUARD + "curl / wget -o <f> (or > <f>, pokey.py api > <f>) then a python json-reading <f> in the same call is denied with: the fetch alone, kitbag.py shape <f>, then read (2026-12-19 jam.dev HTML body)", '2026-12-21T12:00'),
    ('data-live', FAULT_DATA, FAULT_LIVE, 'accepted: data piped from a live call (an API, a kit verb -Json, an own helper: import h; h.call, urllib urlopen) or read by the caller\'s own script: no shape exists before the run; skills/crew/SKILL.md "Files and waits": kitbag.py shape - first, then .get', ''),
    ('spec-load', r'^KeyError: ', r'spec_from_file_location', 'script: devtools.py load_plugins runs when spec_from_file_location loads it under a name sys.modules lacks', '2026-12-08T13:30'),
    ('data-shape', r"^(KeyError: |TypeError: Cannot read properties of (undefined|null)|json\.decoder\.JSONDecodeError: Expecting value|AttributeError: '(str|list|NoneType|int|float|bool)' object has no attribute '(get|keys|items|values)')", None, FAULT_SHAPE, '2026-12-22T06:00'),   # kitty-faults-22: 12-22 02:32 open(f'run{r}.json') over (141, 147), 12-21 23:30 for f in glob(<-Save name>*); kitty-script-32: 12-21 20:20 d['pages'] += after the miss, 20:21 tracker view --json > f (assignees are names); 8c3023d5b: walk cap 4 MB, no-JSON file denied; kitty-script-26: next(<generator>) walked (decide list -Ask -Json {ids, questions}); the 12-18 13:34 JSONDecodeError was pokey.py api > f; json.load(f), cut in its record (json-fetch denies it); kitty-script-28: any() / all(), $F argv, t.find cut (12-21 13:49, 13:55 on a workflow .output)
    ('data-shape', FAULT_DATA, r'\bjson\.loads?\(', FAULT_SHAPE, '2026-12-22T23:00'),   # kitty-script-35: 12-22 16:20 python - <<E on a -Save file found by glob(p)[0]
    ('own-value', FAULT_DATA, r'\s-c\s', 'accepted: the caller\'s own inline code met a value it did not test (a regex miss, an empty list, None): Python names the line; no guard knows a run-time value', ''),
    ('repo-venv', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'[\\/]\.?venv[\\/](Scripts|bin)[\\/]python(\.exe)?["\']?\s','accepted: a product repo\'s venv python (its tests, its code, a -c probe) lacks a third-party package: the repo\'s dependency, no kit script ran; crafty.py check -Dir <module> uses the repo\'s own env', ''),   # faults 2026-12-09: pytest and -c under a sibling repo's venv
    ('py-probe', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'''^(?![\s\S]*[\\/]work[\\/])(?![\s\S]*\S\.py\b)[\s\S]*?-c\s+(["'])\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*|from\s+[\w.]+\s+import\s+[\w, ]+)(?:\s*;\s*(?:import\s+[\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*|from\s+[\w.]+\s+import\s+[\w, ]+))*(?:\s*;\s*print\([^;\n]*\))?\s*;?\s*\1''', 'accepted: an availability probe (python -c of third-party imports and at most one print, e.g. "import fitz; print(1)" or "import pandas"; no work/ path or .py script in the call): the error is its answer', ''),   # faults 2026-12-22: "import pandas" alone
    ('py-foreign', rf"^ModuleNotFoundError: No module named '(?!({_kit_mods()})\b)", r'-c\s+"[^"]*\bimport\s+[\w, ]*\btypes\b[^"]*\bsys\.(path|modules)\b|\btypes\.ModuleType\b', 'accepted: the caller\'s code stubs packages (types.ModuleType) to load a foreign tree\'s files (an extracted zip) whose own imports its folder lacks: the error names the module; the guard reads literal imports only', ''),
    ('py-import', r'^ModuleNotFoundError: No module named',PY_CALL + r'\s+((\S+\s+){0,4}?-c\s|(-X\s+\S+\s+)?\S*[\\/]work[\\/]\S+\.py\b)|\bcd\s+\S*[\\/]work[\\/]\S*\s*(&&|;)',FAULT_GUARD + 'python -c or an agent\'s work/ script (run, Write, Edit) importing a module its sys.path (cwd + literal inserts) and this python lack, a folder that lacks the part (<kit>/skills/pokey for pokey.lib), or a module that shadows its package, is denied with where it lives (kitlib folder), importlib.import_module(<literal>) too, a dotted part no folder holds (pokey.lib.user_cmd: denied with the near names), and a kit module it loads whose own kit imports that sys.path lacks (_kit; a sys.path edit counts only before its first top-level kit import) or whose part (_part(\'x\') -> <module>_x.py) imports a kit module no sys.path line of it names (kitbag: bossy), also when the call names <module>.py in an argument (only a write of it skips); python -c importing a test_*.py / conftest module is denied with pytest <file>::<test>; a third-party one: a note naming the repo venv; only an import inside try skips the check (not any except); script: a kit entry (bossy.py, crafty.py, envy.py, phoney.py, pokey.py) imported by name sets __path__, so <entry>.lib loads under any sys.path order, built paths too; sys.path from sys.argv[N] (+ a literal) reads that path, a relative work/ script path too; a work/ script importing a kitbag_<x> plugin straight: denied with kitbag.plugin(\'<x>\')', '2026-12-22T10:00'),   # kitty-script-33: 12-22 08:14 video_detect.py import kitbag (a part); 03:02 pandas: a third-party probe beside crafty.py calls (venv note)
    ('py-attr', r"^AttributeError: module '[\w.]+' has no attribute|^ImportError: cannot import name", PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + 'python -c using importlib.util after a bare import importlib, a name (from m import x, m.x, alias.x) its local module file does not define, or from <package> import x naming no module, folder or __init__ name (and x.y its module lacks), or import <package>; <package>.x naming no __init__ name or submodule (with the module defining x) is denied with the near names; <pkg>.__version__ of an installed package defining none is denied with importlib.metadata.version', '2026-12-21T20:30'),   # kitty-script-31: 12-21 19:21 import _kit; _kit.log_file
    ('kit-plugin', r"^NameError: name '\w+' is not defined", r'\bkitbag_\w+\b(?!\.py)', FAULT_GUARD + "python -c importing a kitbag_<x> plugin straight (import_module too) (it lacks kitbag's names) is denied with kitbag.plugin('<x>')", '2026-12-09T05:00'),
    ('py-name', r"^NameError: name '\w+' is not defined", PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + 'python -c reading a global name no line sets, imports or defines (no exec / eval / globals() / import * / del in it) is denied with the name and line', '2026-12-09T07:30'),
    ('py-anchor', r'^ValueError: substring not found', PY_CALL + r'\s+(\S+\s+){0,4}?-c\s', FAULT_GUARD + "python -c s = open(<literal file> or p = '<file>').read() ('rb' + decode, newline='' kept) then a top-level s.index / rindex('<literal>') the file lacks is denied (the CRLF form named when that is there): Grep the anchor, the Edit tool, or .find() and -1", '2026-12-21T14:00'),
    ('own-anchor', r'^ValueError: substring not found', None, 'accepted: the caller\'s own script file or heredoc cut its run-time text at an anchor it did not find (Python names the line); no guard knows a run-time text', ''),
    ('ref-missing', r'fatal: Needed a single revision', r'\bgit\b', FAULT_GUARD + 'git rev-parse of a ref the repo lacks that starts longer ones (a cut branch name) is denied with those refs; rev-parse --short / --verify with 2+ refs is denied', '2026-12-09T07:30'),
    ('sha-missing', r"fatal: (Not a valid object name|bad object) |fatal: ambiguous argument '(?:[^']*\.\.\.?)?[0-9a-f]{7,40}(?:[\^~:][^']*)?': unknown revision", r'\bgit\b', FAULT_GUARD + 'git show / diff / log / cat-file of a hex sha the repo lacks (no fetch in the call) is denied with the fetch and MR-head refs', '2026-12-18T05:00'),
    ('board-msg-sender', r'^usage: board msg', FAULT_KIT, FAULT_GUARD + 'board msg with no -Agent / -From / -Session in a call whose board check / beat / leave names one -Session runs with that -Session (rewritten); script: the sender from -Session or KIT_AGENT / CLAUDE_AGENT', '2026-12-21T20:00'),
    ('prose-refused', r'refused: \d+ prose finding', None, 'accepted: a kit prose check refusing by design (wt commit, mr, tracker): its line names the fix (rewrite, same facts, or -ProseOk <why>)', ''),
    ('tracker-verb', r'^usage: crafty\.py tracker', r'crafty\.py\s+tracker\s+(find|search|query|get|show|ls)\b', 'accepted: a guessed search verb; tracker_verb.py prints a hint after the usage line: `list [<list>] [-All] [-Assignee <person>]`, `view <id>`', ''),
    ('ui-timeout', r'^playwright\._impl\._errors\.TimeoutError', None, 'accepted: the caller\'s own browser step did not find or click its element in time (the error names the locator and its call log); no guard knows a page state', ''),
    ('decide-record-flags', r'^usage: decide record\b', FAULT_KIT, 'script: decide record names each missing or wrong flag after its usage line (an unknown -Gate lists the gates); -Task <id> alone stands for -Item', '2026-12-18T12:30'),
    ('kit-usage', r'^usage:', FAULT_KIT, '', ''),
    ('kit-verb', r'.', FAULT_KIT, 'accepted: a kit verb refusing by design (calls.jsonl rc; friction: bossy.py learn)', ''),
    ('own-assert', r'^AssertionError\b', None, 'accepted: the caller\'s own assert stopped its script (a scripted replace\'s miss check, nothing written); base-tools (2026-12-01) sends edits to the Edit tool', ''),
    ('own-script-check', r'^Error: (?!Cannot find module|ENOENT|EACCES|spawn )', r'work[\\/]agents[\\/].*\bnode\s+\S+\.m?js\b|\bnode\s+\S*work[\\/]agents[\\/]\S+\.m?js\b', 'accepted: an agent\'s own node script (in its work/agents folder) threw its own check (a login or capture it expected), nothing the kit runs', ''),
    ('file-locked', r'being used by another process|Device or resource busy|Text file busy', None, '', ''),
    ('json-extra', r'JSONDecodeError: Extra data', r'^(?!.*sys\.stdin).*(\bjson\.load\(\s*open\(|=\s*open\([^)]*\)\.read\(\))',FAULT_GUARD + 'python json.load / json.loads of a file (up to 4 MB) holding two documents or text after one, with no except or raw_decode, is denied with raw_decode', '2026-12-18T13:28'),
    ('json-live', r'JSONDecodeError: Extra data', r'[\\/]work[\\/]\S+\.py\b', 'accepted: the caller\'s own script parsed live output (a CLI printing two documents, a log); no guard knows a run-time text: raw_decode the first, or read the file the CLI writes (skills/crew/SKILL.md "Files and waits")', ''),
    ('json-input', r'JSONDecodeError|is not valid JSON|Unexpected token .* in JSON', None, 'doc: skills/crew/SKILL.md "Files and waits" (JSON read by code: exit code, first 200 chars); lesson crafty: a CLI can print warnings or two JSON documents: raw_decode the first, or read the file it writes; script: kit logs append each line whole (no torn calls.jsonl lines), pokey.py api -Save keeps a JSON body whole up to 4 MB (it cut at 200 KB: 12-19, 12-21 23:35); guard: json.loads of a document\'s text value that does not parse is denied, in a for f in [<files>] loop that reads f again too (12-21 20:51)', '2026-12-22T06:00'),
    ('query-refused', r'"errorClass":\s*"INVALID_INPUT"|\b[A-Z]{2,}QL Syntax Error', None, 'accepted: a data service refused the caller\'s own query text (its message names the line and position); no guard knows a query language', ''),
    ('jdk-path', r'\b(javac|java|jshell|jar): command not found', None, FAULT_GUARD + 'a bare java / javac / jshell / jar in Git Bash runs as "$JAVA_HOME/bin/<tool>" (PATH can hold the JDK in Windows form)', '2026-12-01'),
    ('git-ref', r"fatal: (Needed a single revision|ambiguous argument '[^']*': unknown revision|bad revision)", r'\bgit\b', 'accepted: a guessed branch or ref git names as missing; no guard: 3 of 4 hits fetched it in the same call (git branch -r --list \'<remote>/<glob>*\' lists the real ones)', ''),
    ('path-missing', r'is not recognized as the name of a script file', None, FAULT_PATH, '2026-12-11T11:30'),
    ('cmdline-long', r'WinError 206', None, 'helper: pokey.py api -Body @<file> (pokey SKILL.md): a body never rides the command line; the caller\'s own subprocess argv over 32,767 chars: Windows refuses it, no guard sees it', '2026-12-08T10:00'),
    ('not-found', r'command not found|is not recognized as (the name of )?a|No module named', None, '', ''),
    ('probe', r'^(ls|cat|grep|head|tail|wc|find|stat|cd|du|file|diff|cmp|sed|rg):', None, 'accepted: a look at a path that is not there (no fix)', ''),
    ('own-file', r'^FileNotFoundError: ', r'(?s)^(?!.*\s-c\s).*(?:' + FAULT_OWN_PY + ')', 'accepted: the caller\'s own script opened a file its run names (a step before it failed, e.g. a subprocess it did not check): no guard knows a run-time name; Python names the line', ''),
    ('path-missing', r'No such file or directory|Cannot find path|does not exist|cannot find the (file|path)|FileNotFoundError', None, FAULT_PATH, '2026-12-22T23:50'),   # kitty-script-36: 12-21..22 git show | python -m pyflakes - (3 agents)
    ('py-exception', r'^Traceback|^[\w.]+(Error|Exception): ', None, '', ''),
    ('ps-quote', r'.', r"\bpwsh\b[^\n]*-Command\s+'[^']*[^']''[^']", FAULT_GUARD + "'' inside a single-quoted Bash word (PowerShell's escaped quote) vanishes in Bash: denied, the message names '\\'' or a .ps1", '2026-12-02'),   # last: any more specific class wins; ref-ok: classifies agents' past shell faults
]
FAULT_KNOWN = re.compile('|'.join(c[1] for c in FAULT_CLASSES if c[0] in ('py-shim-quote', 'msys-path', 'java-escape', 'wrapper-path')))   # error text that marks a fault even under exit 0 (a pipe hides it)
FAULT_PYMOD = re.compile(r'(?m)^ModuleNotFoundError: ')   # python x.py | tail: exit 0, counted for a python run with no || fallback
FAULT_READ = re.compile(r'^\s*(cd\s+\S+\s*(&&|;)\s*)?(cat|grep|rg|sed|awk|head|tail|less|git\s+(-C\s+\S+\s+)?(show|diff|log|grep)|Get-Content|Select-String)\b|.*\blearn\b[^|;&\n]*\s-(Show|Stats)\b(?!.*(;|&&))|.*\bnote\s+(inject|find|list|show|why)\b(?!.*(;|&&))')   # signals and notes quote fault text
FAULT_SECRET = re.compile(r'(?i)(-{1,2}(?:passw\w*|token|secret|api-?key|pwd)[\s=]+|\bmysql\w*\b[^|;&\n]*?\s-p(?=\S)|\s-u\s+[^\s:]+:|//[^/\s:@]+:)[^\s\'"]+')

def fault_known(cmd, text):
    """Known fault text under exit 0: near the top of the output, never a read of a file that quotes it (a lesson, this code)."""
    t, c = str(text)[:400], cmd or ''
    if FAULT_READ.match(c):
        return False
    return bool(FAULT_KNOWN.search(t) or (FAULT_PYMOD.search(t) and re.search(PY_CALL + r'\s', c) and '||' not in c))

def fault_mask(t, n=200, tail=0):
    """mask() plus the spaced and short secret forms (-Password x, -u user:pw, mysql -px), then cut to n (+ its last `tail` chars)."""
    s = FAULT_SECRET.sub(lambda m: m.group(1) + '[redacted]', mask(str(t)))
    return s if len(s) <= n + tail else s[:n] + (' ;...; ' + s[-tail:] if tail else '')   # ';': no class regex spans the cut
FAULT_SKIP = re.compile(r'(?i)kit guard|PreToolUse|hook (error|denied)|\[(Request|Tool call) interrupted|doesn.t want to proceed|Permission (to use|for this command)|<tool_use_error>(?!Error: No such tool)|user (rejected|denied)')
FAULT_ERR = re.compile(r"(?i)error|exception|not found|not recognized|denied|cannot|can't|failed|fatal|unexpected|invalid|illegal|no such|missing|refused|timed? ?out|^usage:")
FAULT_HEAD = re.compile(r'(?i)^(exit code|process exited with code|the command exited with code|chunk id|wall time|original token count|output:|created at|completed at)\b')
ANSI = re.compile(r'\x1b\[[\d;]*[A-Za-z]')

def fault_norm(line):
    """A signature line: masked, paths, quoted text and numbers folded, 140 chars."""
    s = re.sub(r'"[^"]{0,200}"|\'[^\']{0,200}\'|`[^`]{0,200}\'', '<s>', mask(line))
    s = re.sub(r'(?:[A-Za-z]:)?(?:[\\/][^\s\\/:\'",;()<>]+){2,}[\\/]?|[A-Za-z]:[\\/][^\s:\'",;()<>]*', '<path>', s)
    return re.sub(r'\s+', ' ', re.sub(r'\b(?=\w*\d)[0-9a-fA-F-]{6,}\b|\b\d+\b', '<n>', s)).strip()[:140]

def fault_line(text):
    """The first error line of a failed command's output ('' = none: nothing to act on)."""
    ls = [x.strip() for x in ANSI.sub('', str(text)).splitlines() if x.strip() and not FAULT_HEAD.match(x.strip())]
    if any(x.startswith('Traceback') for x in ls):
        return next((x for x in reversed(ls) if re.match(r'[\w.]+(Error|Exception|Exit)\b', x)), ls[-1])
    return next((x for x in ls if FAULT_ERR.search(x) and not re.match(r'(File "|at |\+ |\||- )', x)), '')   # '- ' / '|': lesson and table lines a kit verb prints

def fault_class(cmd, text):
    """(class, prevention, since) of one failed command."""
    for m in re.finditer(r'[^\s\'";|&]+\.ps1\b', cmd or ''):   # ref-ok: an agent's own old script in a past command
        p = re.sub(r'^/([A-Za-z])/', r'\1:/', m.group(0).replace('\\', '/'))
        if '/work/agents/' in p and osp.isfile(p) and ps_case(read(p)):
            return FAULT_CLASSES[0][0], FAULT_CLASSES[0][3], FAULT_CLASSES[0][4]
    text = ANSI.sub('', text)
    for cls, orx, crx, prev, since in FAULT_CLASSES[1:]:
        if re.search(orx, text, re.M) and (not crx or re.search(crx, cmd or '')):
            return cls, prev, since
    return 'exit', '', ''

def fault_roots():
    """(harness, root, glob) of the Claude Code transcript tree (_kit.vendors transcript adapter; KIT_TRANSCRIPTS overrides)."""
    return [('claude', os.environ.get('KIT_TRANSCRIPTS') or claude_project_dir(main_clone(KIT_DIR)), '**/*.jsonl')]

def _fault_calls(h, o, pend):
    """Yield (tool, cmd, rc, text, at) failed calls of one transcript record; pend: call id -> (tool, cmd) across lines."""
    if h == 'claude':
        for c in ((o.get('message') or {}).get('content') or []) if isinstance((o.get('message') or {}).get('content'), list) else []:
            if c.get('type') == 'tool_use' and c.get('name') in FAULT_TOOLS:
                pend[c.get('id')] = (c['name'], fault_mask((c.get('input') or {}).get('command') or '', 600, 600))   # head + tail: a class's cue can sit at the end (| python ... sys.stdin)
            elif c.get('type') == 'tool_result' and c.get('tool_use_id') in pend:
                tool, cmd = pend.pop(c['tool_use_id'])
                body = c.get('content')
                text = body if isinstance(body, str) else '\n'.join(str(x.get('text') or '') for x in body or [] if isinstance(x, dict))
                m = re.match(r'\s*Exit code (\d+)', text)
                if m or c.get('is_error') or fault_known(cmd, text):
                    yield tool, cmd, int(m.group(1)) if m else int(bool(c.get('is_error'))), text, o.get('timestamp') or ''

FAULT_TOOLS = {'Bash', 'PowerShell'}
FAULT_WANT = re.compile(r'"tool_use"|"tool_result"')

def fault_scan(days=1):
    """Read new transcript lines (byte cursor per file, durable faults-cursor) and append each failed command to audit/<day>/faults.jsonl."""
    cur_f = kit_path('faults-cursor', True)
    cur = (load_json(cur_f)[0] or {}) if osp.isfile(cur_f) else {}
    cut, n = time.time() - days * 86400, 0
    for h, root, pat in fault_roots():
        for f in glob.glob(osp.join(root, pat), recursive=True) if osp.isdir(root) else []:
            st = os.stat(f)
            if st.st_mtime < cut:
                continue
            c = cur.get(f) or {}
            off = c.get('off', 0) if c.get('off', 0) <= st.st_size else 0
            if off == st.st_size:
                continue
            pend = dict(c.get('pend') or {})
            old = '' if f in cur else datetime.datetime.fromtimestamp(cut - 86400, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')   # no cursor: older lines were scanned
            agent = re.sub(r'^agent-|\.jsonl$', '', osp.basename(f))
            with open(f, 'rb') as fh:
                fh.seek(off)
                data = fh.read()
            end = data.rfind(b'\n') + 1
            for raw in data[:end].split(b'\n'):
                line = raw.decode('utf-8', 'replace')
                if not FAULT_WANT.search(line):
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not o.get('timestamp') or str(o['timestamp']) < old:   # api-request-blob lines replay earlier calls: once was a second hit stamped at scan time (a false leak)
                    continue
                for tool, cmd, rc, text, at in ([] if pend.get('skip') else _fault_calls(h, o, pend)):
                    first = fault_line(text)
                    if not first or FAULT_SKIP.search(text[:400]):
                        continue
                    cls, prev, _ = fault_class(cmd, text)
                    rec = {'at': at or kit_stamp(), 'harness': h, 'agent': agent, 'tool': tool, 'rc': rc, 'cls': cls, 'sig': f'{cls} {fault_norm(first)}',
                           'line': fault_mask(first), 'cmd': fault_mask(re.sub(r'\s+', ' ', cmd), 200, 300), 'prevent': prev}   # the tail: a class shipped later relabels on it
                    day = datetime.date.fromisoformat(rec['at'][:10]) if re.match(r'\d{4}-\d\d-\d\d', rec['at']) else None
                    with open(log_file('faults', day, create=True), 'a', encoding='utf-8') as out_f:
                        out_f.write(json.dumps(rec, ensure_ascii=False) + '\n')
                    n += 1
            cur[f] = {'off': off + end, 'pend': dict(list(pend.items())[-50:])}
    # a cursor lives a day past the scan window (12k entries = 5.6 MB rewritten per scan, 2026-12-11); a resumed file skips its older lines
    state_write(cur_f, {f: c for f, c in cur.items() if osp.isfile(f) and os.stat(f).st_mtime >= cut - 86400})
    return n

def fault_items(days=7):
    """Signatures of the last `days` days: [{sig, cls, hits, agents, days, open, prevent, examples}], most hits first. Recurring =
    scriptFaults.minHits hits from scriptFaults.minAgents agents or on 2+ days; open = recurring with no prevention, or a hit after it.
    One agent's same command and error counts once, at its first time (a replayed transcript line or a retry is no new hit)."""
    groups, mh, ma = {}, kit_param('scriptFaults.minHits'), kit_param('scriptFaults.minAgents')
    known, recs, seen = {c[0]: c[3] for c in FAULT_CLASSES}, [], set()
    order = {c[0]: i for i, c in reversed(list(enumerate(FAULT_CLASSES)))}   # a class's first row
    for i in range(days):
        f = log_file('faults', datetime.date.today() - datetime.timedelta(days=i))
        for line in open(f, encoding='utf-8') if osp.isfile(f) else []:
            try:
                recs.append(json.loads(line))
            except ValueError:
                continue
    for r in sorted(recs, key=lambda x: str(x.get('at', ''))):
        if (r.get('agent'), r.get('cmd'), r.get('line')) in seen:
            r['dup'] = True
        seen.add((r.get('agent'), r.get('cmd'), r.get('line')))
    for r in sorted((x for x in recs if not x.get('dup')), key=lambda x: str(x.get('at', '')), reverse=True):
            c2 = fault_class(r.get('cmd', ''), r.get('line', ''))[0]   # a class shipped after the scan relabels older records (their first error line)
            if known.get(c2) and (not known.get(r['cls']) or order.get(c2, 99) < order.get(r['cls'], 99)):   # over no prevention, or a class listed after it
                r.update(cls=c2, sig=f"{c2} {fault_norm(r.get('line', ''))}", prevent=known[c2])
            g = groups.setdefault(r['sig'], {'sig': r['sig'], 'cls': r['cls'], 'hits': 0, 'agents': set(), 'days': set(), 'harness': set(), 'last': '', 'examples': []})
            g['hits'] += 1; g['agents'].add(r.get('agent')); g['days'].add(r['at'][:10]); g['harness'].add(r.get('harness'))
            if r.get('harness', 'claude') == 'claude' or not str(r.get('prevent') or '').startswith(FAULT_GUARD):   # Bash-only guard checks skip the others
                g['last'] = max(g['last'], r['at'])
            if len(g['examples']) < 3:
                g['examples'].append(f"{r['at'][:16]} {r.get('agent', '')[:10]} {r['cmd'][:110]} -> {r['line'][:110]}")
    prev = {c[0]: (c[3], c[4]) for c in FAULT_CLASSES}
    out_l = []
    for g in groups.values():
        p, since = prev.get(g['cls'], ('', ''))
        rec = g['hits'] >= mh and (len(g['agents']) >= ma or len(g['days']) >= 2)
        g.update(prevent=p, due=rec and not p.startswith('accepted') and (not p or g['last'][:len(since)] > since), recurring=rec, agents=len(g['agents']), days=len(g['days']), harness=sorted(x for x in g['harness'] if x))
        out_l.append(g)
    return sorted(out_l, key=lambda g: (not g['due'], not g['recurring'], -g['hits']))

def cmd_faults(a):
    """faults [scan] [--days 7] [--all] [--json] | faults next [--n 3]: capture new failed commands, then the open and recurring script-fault items."""
    flags, rest = parse_opts(a, ('--n', '--days'))
    days = int(flags.get('--days') or 7)
    new = fault_scan(min(days, 2))   # transcripts written in the last 2 days (a byte cursor each); items: the whole window
    items = fault_items(days)
    if '--json' in flags:
        print(json.dumps({'new': new, 'items': items}, indent=1))
        return 0
    if 'next' in rest:
        op = [g for g in items if g['due']]
        for g in op[:int(flags.get('--n') or 3)]:
            print(f"{g['sig']} · {g['hits']} hit(s), {g['agents']} agent(s), {g['days']} day(s) · {'leak: ' + g['prevent'] if g['prevent'] else 'no prevention'}\n  e.g. {g['examples'][0]}")
        print(f'faults next: {len(op)} open script-fault(s) ({new} new failed call(s) captured)')
        return 0
    full = '--all' in flags   # default: open + 10 recurring rows, the prevention's kind only (an 18k-char list per call, ctx round 7)
    rows = items[:40] if full else [g for g in items if g['due']] + [g for g in items if g['recurring'] and not g['due']][:10]
    for g in rows:
        p = g['prevent'] if full else g['prevent'].split(':')[0].split(' (')[0]
        print(f"{'OPEN' if g['due'] else 'rec ' if g['recurring'] else '    '} {g['hits']:>4} {g['agents']:>3}a {g['days']}d  {g['sig'] if full else g['sig'][:120]}{'  [' + p + ']' if p else ''}")
    print(f"faults: {len(items)} signature(s), {sum(g['recurring'] for g in items)} recurring, {sum(g['due'] for g in items)} open, {new} new call(s)" + ('' if full else ' (every row, whole prevention: --all)'))
    return 0

def json_shape(v, depth, pad=''):
    """Lines of v's type tree: dict keys, list length + item types, a JSON string flagged; depth levels deep."""
    if isinstance(v, dict):
        out_l = [f'{pad}{{{len(v)} key(s)}}']
        for k, x in list(v.items())[:30]:
            sub = json_shape(x, depth - 1, pad + '  ') if depth > 0 else [f'{pad}  {type(x).__name__}']
            out_l.append(f'{pad}  {k!r}: ' + sub[0].strip()); out_l += sub[1:]
        return out_l + ([f'{pad}  ... {len(v) - 30} more'] if len(v) > 30 else [])
    if isinstance(v, list):
        kinds = sorted({type(x).__name__ for x in v})
        head = f"{pad}[{len(v)}] of {' | '.join(kinds) or 'nothing'}"
        return [head] + (json_shape(v[0], depth - 1, pad + '  ')[1:] if v and depth > 0 and isinstance(v[0], (dict, list)) else [])
    if isinstance(v, str):
        return [f"{pad}str {v[:40]!r}{' (JSON text: json.loads it first)' if v.lstrip()[:1] in ('{', '[') else ''}"]
    return [f'{pad}{type(v).__name__} {v!r}'[:80]]

def json_get(v, path):
    """(value, '') at a dotted path (key, list index, or key=value: the first list item whose key holds value as JSON spells it), else (None, the
    segment that missed); the longest run of segments matches first (dotted keys usage.context.x, dotted values path=a/b.py)."""
    segs, i = [s for s in path.split('.') if s], 0
    while i < len(segs):
        for j in range(len(segs), i, -1):
            seg = '.'.join(segs[i:j])
            k, eq, want = seg.partition('=')
            if isinstance(v, list) and eq:
                hit = [x for x in v if isinstance(x, dict) and k in x and (x[k] if isinstance(x[k], str) else json.dumps(x[k])) == want]
            elif isinstance(v, list) and re.fullmatch(r'-?\d+', seg):
                hit = [v[int(seg)]] if -len(v) <= int(seg) < len(v) else []
            else:
                hit = [v[seg]] if isinstance(v, dict) and seg in v else []
            if hit:
                v, i = hit[0], j
                break
        else:
            return None, segs[i]
    return v, ''

def shape_get(doc, paths):
    """Print each --get path's value, capped near usage.context.bigResultTokens (an agent's own field-printing script: 12 results of 5.7k tokens, usage -Context 12-22)."""
    try:
        from _kit.params import num as pnum
        cap = int(pnum('usage.context.bigResultTokens') or 8000) * 3   # ~3 characters a token of indented JSON
    except Exception:
        cap = 24000
    rc = 0
    for p in (x.strip() for x in paths.split(',') if x.strip()):   # a comma inside a key or value cannot be named
        if cap <= 0:
            print(f'== {p}: not shown, the output cap is reached (ask for it alone)')
            rc = 1
            continue
        v, miss = json_get(doc, p)
        if miss:
            print(f'== {p}: no {miss!r} (kitbag.py shape <file> lists the keys)')
            rc = 1
            continue
        t = v if isinstance(v, str) else json.dumps(v, indent=1, ensure_ascii=False)
        print(f'== {p}\n{t[:cap]}' + (f'\n... {len(t) - cap} more characters cut: a deeper --get path' if len(t) > cap else ''))
        cap = max(0, cap - len(t) - len(p) - 4)
    return rc

def cmd_shape(a):
    """shape <file|-> [--depth 3] [--get <path>[,<path>]]: the type tree of a JSON file (several documents or JSON lines: each counted, the first
    shown); --get: only those values of the first, e.g. agents.id=B-1.findings."""
    flags, rest = parse_opts(a, ('--depth', '--get'))
    src = rest[0] if rest else '-'
    if src != '-' and not osp.isfile(src):
        print(f'shape: no file {src}')
        return 2
    if src == '-':
        text = sys.stdin.read()
    else:
        with open(src, encoding='utf-8-sig', errors='replace') as fh:
            text = fh.read()
    first, n, i, dec, ws = None, 0, 0, json.JSONDecoder(), re.compile(r'\s*')
    while (i := ws.match(text, i).end()) < len(text):   # match from i: no copy of the rest per document (JSON lines stay linear)
        try:
            doc, i = dec.raw_decode(text, i)
        except ValueError as e:
            print(f'shape: not JSON at char {i} ({e}); text: {text[i:i + 200]!r}')
            return 1
        first, n = (doc if n == 0 else first), n + 1
    if not n:
        print('shape: empty input')
        return 1
    if flags.get('--get'):
        return shape_get(first, flags['--get'])
    print(f'{n} JSON document(s); the first:' if n > 1 else 'one JSON document:')
    print('\n'.join(json_shape(first, int(flags.get('--depth') or 3))))
    return 0

# ---- popups: name the program behind a console window on the desktop (Windows Terminal's default-terminal handoff)
def _k32():
    """kernel32 / user32 with argtypes and restype set (64-bit handles and pointers kept whole)."""
    import ctypes
    from ctypes import wintypes as w
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32   # arch-ok: cmd_popups calls it on os.name == 'nt' only
    for fn, args, res in [('CreateToolhelp32Snapshot', [w.DWORD, w.DWORD], w.HANDLE), ('Process32FirstW', [w.HANDLE, ctypes.c_void_p], w.BOOL),
                          ('Process32NextW', [w.HANDLE, ctypes.c_void_p], w.BOOL), ('CloseHandle', [w.HANDLE], w.BOOL),
                          ('OpenProcess', [w.DWORD, w.BOOL, w.DWORD], w.HANDLE), ('QueryFullProcessImageNameW', [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)], w.BOOL),
                          ('FreeConsole', [], w.BOOL), ('AttachConsole', [w.DWORD], w.BOOL), ('GetConsoleWindow', [], w.HWND)]:
        getattr(k32, fn).argtypes, getattr(k32, fn).restype = args, res
    u32.IsWindowVisible.argtypes, u32.IsWindowVisible.restype = [w.HWND], w.BOOL
    return ctypes, w, k32, u32

def _procs():
    """{pid: (ppid, exe name)} from one Toolhelp snapshot (no WMI: a 250 ms poll stays cheap)."""
    ctypes, w, k32, _ = _k32()
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('module', w.DWORD),
                    ('threads', w.DWORD), ('ppid', w.DWORD), ('prio', ctypes.c_long), ('flags', w.DWORD), ('exe', ctypes.c_wchar * 260)]
    snap, e, out = k32.CreateToolhelp32Snapshot(2, 0), Entry(), {}
    e.size = ctypes.sizeof(Entry)
    more = k32.Process32FirstW(snap, ctypes.byref(e))
    for _ in range(1 << 20):   # bound: more processes than any machine runs
        if not more:
            break
        out[e.pid] = (e.ppid, e.exe)
        more = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out

def _exe_path(pid):
    ctypes, w, k32, _ = _k32()
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ''
    buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else ''

def _console_app(path, cache={}):
    """True for a console-subsystem exe (PE optional header Subsystem 3): only those get a console window."""
    if path not in cache:
        try:
            with open(path, 'rb') as f:
                head = f.read(4096)
            pe = int.from_bytes(head[0x3C:0x40], 'little')
            cache[path] = head[:2] == b'MZ' and int.from_bytes(head[pe + 0x5C:pe + 0x5E], 'little') == 3
        except (OSError, ValueError):
            cache[path] = False
    return cache[path]

def _visible_console(pid):
    """True when pid's console has a visible window (attach, read, detach); hidden and no-window consoles have none."""
    _, _, k32, u32 = _k32()
    vis = False
    k32.FreeConsole()
    try:
        if k32.AttachConsole(pid) and (hw := k32.GetConsoleWindow()):
            vis = bool(u32.IsWindowVisible(hw))
    finally:
        k32.FreeConsole()
        k32.AttachConsole(0xFFFFFFFF)   # ATTACH_PARENT_PROCESS: back on the caller's console
    return vis

POPUPS_LOG_MB = 1   # popups.log rotates to popups.log.1 past this size

def cmd_popups(a):
    """popups [--minutes 30] | --exe <path>: on each OpenConsole -Embedding (svchost starts it: a new visible console handed to
    Windows Terminal), log the console programs that got a console of their own (a new conhost child) in the 4 s before; CULPRIT
    = the one whose console window is visible. --exe: console | gui for one program."""
    flags, _ = parse_opts(a, ('--minutes', '--exe'))
    if flags.get('--exe'):
        if not osp.isfile(flags['--exe']):
            print(f"popups: no such file {flags['--exe']}", file=sys.stderr)
            return 2
        print('console' if _console_app(flags['--exe']) else 'gui')
        return 0
    try:
        mins = float(flags.get('--minutes') or 30)
        if not 0 <= mins < float('inf'):   # also nan
            raise ValueError
    except ValueError:
        print('usage: kitbag.py popups [--minutes <n >= 0>] | --exe <path>', file=sys.stderr)
        return 2
    if os.name != 'nt':
        print('popups: Windows only (the default-terminal handoff); other OSes open no console window for a background child')
        return 0
    end, log, hits = time.time() + 60 * mins, osp.join(kit_path('logs', create=True), 'popups.log'), 0
    seen, born = _procs(), {}
    while time.time() < end:   # bounded by --minutes
        time.sleep(0.25)
        now, cur = time.time(), _procs()
        fresh = [p for p in cur if p not in seen]
        for pid in fresh:
            born[pid] = (now, cur[pid][0], cur[pid][1], _exe_path(pid))
        seen = cur
        born = {p: b for p, b in born.items() if now - b[0] <= 6}
        for pid in fresh:
            if born[pid][2].lower() != 'openconsole.exe' or cur.get(born[pid][1], (0, ''))[1].lower() != 'svchost.exe':
                continue
            chain = lambda p: ' <- '.join(n for n in [cur.get(p, (0, '?'))[1], cur.get(cur.get(p, (0, ''))[0], (0, '?'))[1]])
            sus = [(q, b) for q, b in born.items() if now - b[0] <= 4 and b[2].lower() not in ('conhost.exe', 'openconsole.exe') and b[3]
                   and _console_app(b[3]) and any(c[1] == q and c[2].lower() == 'conhost.exe' for c in born.values())]
            time.sleep(1.5)   # the client attaches to the handed-off console after it starts; param-ok: settle pause
            hit = {q for q, b in sus if _visible_console(q)}
            rows = [f"{time.strftime('%Y-%m-%dT%H:%M:%S')} WINDOW OpenConsole {pid}: {len(hit)} culprit(s) of {len(sus)} suspect(s)"] + [
                f"  {'CULPRIT' if q in hit else 'suspect'} {b[2]} {q} {b[3]} <- {chain(b[1])}" for q, b in sorted(sus, key=lambda x: x[0] not in hit)]
            hits += 1
            try:
                print('\n'.join(rows), flush=True)
            except OSError:   # a console stdout can go stale after the attach probe: the log has it
                pass
            if osp.isfile(log) and osp.getsize(log) > POPUPS_LOG_MB << 20:
                os.replace(log, log + '.1')
            with open(log, 'a', encoding='utf-8') as fh:
                fh.write('\n'.join(rows) + '\n')
    print(f'popups: {hits} window(s) in {mins:g} min; log {log}')
    return 0

COMMANDS = {'faults': cmd_faults, 'shape': cmd_shape, 'popups': cmd_popups}
ARGS = {'faults': ({'--json', '--all'}, {'--n', '--days'}, False), 'shape': (set(), {'--depth', '--get'}, False),
  'popups': (set(), {'--minutes', '--exe'}, False)}
